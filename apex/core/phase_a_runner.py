from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from apex.core.config_loader import load_channel_config
from apex.core.schema import EngineType, LanguageTrack, MasterTimeline, MoodTag
from apex.core.script_tournament import ResearchDossier, ScriptTournamentEngine, fetch_live_research
from apex.core.secrets_registry import assert_minimum_production_secrets, preflight_secrets_report
from apex.core.timeline_builder import build_audio_first_timeline, save_master_timeline
from apex.core.vision_qa import VisionDirectorQA
from apex.providers.ai_visual.api_stills import FreeImageAPIRouter
from apex.providers.llm.router import FreeTierLLMRouter
from apex.providers.motion_gfx.studio import BroadcastMotionStudio
from apex.providers.stock.engine import SmartStockEngine
from apex.providers.tts.engine import DualLanguageVoiceEngine


STAGES = (
    "preflight", "research", "script", "voice", "direct", "stock",
    "api_stills", "motion_gfx", "package_kaggle",
)
SECRET_NAME_PATTERN = re.compile(
    r"(^|[._-])(?:\.env(?:\..*)?|client[_-]?secret|credentials?|oauth|"
    r"youtube[_-]?token|access[_-]?token|refresh[_-]?token|tokens?|api[_-]?key|"
    r"private[_-]?key|secrets?|service[_-]?account|id_rsa|id_ed25519)(?:$|[._-])",
    re.I,
)
SECRET_VALUE_PATTERNS = (
    re.compile(r"(?i)\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"(?i)\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"(?i)\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(r"\b[0-9]{8,}:[A-Za-z0-9_-]{25,}\b"),
    re.compile(r'''(?im)\b(?:[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|PRIVATE_KEY))\s*[:=]\s*["']([A-Za-z0-9_./+=:-]{12,})["']'''),
    re.compile(r'''(?im)\b(?:[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|PRIVATE_KEY))\s*[:=]\s*([A-Za-z0-9_./+=:-]{24,})\s*(?:\#.*)?
)


def _is_secret_path(path: Path) -> bool:
    names = [part for part in path.parts]
    for name in names:
        if name.casefold() == "secrets_registry.py":
            continue
        if name.casefold() in {".env", "client_secret.json", "youtube_token.pickle", "token.pickle"}:
            return True
        if Path(name).suffix.casefold() in {".pem", ".p12", ".pfx", ".key"}:
            return True
        if SECRET_NAME_PATTERN.search(name):
            return True
    return False


def assert_bundle_secret_free(bundle_dir: Path) -> bool:
    """Raise before release if a bundle filename or text payload resembles a credential."""
    root = Path(bundle_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Kaggle bundle directory does not exist: {root}")
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if _is_secret_path(Path(path.relative_to(root))):
            raise ValueError(f"Secret-bearing filename is forbidden in Kaggle bundle: {path.relative_to(root)}")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"Could not inspect bundle file {path}: {exc}") from exc
        if b"\x00" in data[:4096]:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if path.suffix.casefold() == ".json":
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            def inspect_keys(value: Any) -> bool:
                if isinstance(value, dict):
                    for key, child in value.items():
                        normalized = str(key).casefold().replace("-", "_")
                        if re.search(r"(?:api_key|access_token|refresh_token|secret|password|credential|private_key)", normalized):
                            if child not in (None, "", [], {}):
                                return True
                        if inspect_keys(child):
                            return True
                elif isinstance(value, list):
                    return any(inspect_keys(child) for child in value)
                return False
            if parsed is not None and inspect_keys(parsed):
                raise ValueError(f"Credential-bearing JSON key found in Kaggle bundle file: {path.relative_to(root)}")
        for pattern in SECRET_VALUE_PATTERNS:
            if pattern.search(text):
                raise ValueError(f"Secret-like token or credential assignment found in Kaggle bundle file: {path.relative_to(root)}")
    return True


def copy_apex_source(repo_root: Path, bundle_dir: Path) -> Path:
    """Copy the pure-Python APEX package into a bundle, excluding tests and credential files."""
    source = Path(repo_root).resolve() / "apex"
    destination = Path(bundle_dir).resolve() / "apex_src" / "apex"
    if not source.is_dir():
        raise FileNotFoundError(f"APEX source package was not found: {source}")
    if destination.exists():
        shutil.rmtree(destination)
    copied = 0
    for item in sorted(source.rglob("*.py")):
        relative = item.relative_to(source)
        if "__pycache__" in relative.parts or "tests" in relative.parts or item.suffix in {".pyc", ".pyo"}:
            continue
        if _is_secret_path(relative):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        copied += 1
    if copied < 1 or not (destination / "__init__.py").is_file():
        raise RuntimeError("APEX source package copy is incomplete.")
    return destination


class PhaseARunner:
    """Resumable Phase A orchestration with deterministic stage-input/output checkpoints."""

    def __init__(self, topic: str, *, channel: str = "swc_documentary", work_dir: Path = Path("working/apex"),
                 repo_root: Optional[Path] = None, services: Optional[dict[str, Any]] = None,
                 env: Optional[dict[str, str]] = None, min_free_gb: float = 2.0,
                 mode: str = "full_production", fix_shot_id: str = "") -> None:
        if mode not in {"full_production", "smoke_test_60s", "fix_shot_only"}:
            raise ValueError("mode must be full_production, smoke_test_60s, or fix_shot_only.")
        self.mode = mode
        self.fix_shot_id = str(fix_shot_id).strip()
        self.topic = str(topic).strip()
        if len(self.topic) < 3:
            raise ValueError("topic must contain at least three characters.")
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
        self.work_dir = Path(work_dir).resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.channel = channel
        self.services = dict(services or {})
        self.env = dict(os.environ if env is None else env)
        if env is None:
            env_file = self.repo_root / "config" / ".env"
            if env_file.is_file():
                for line in env_file.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#") or "=" not in stripped:
                        continue
                    key, value = stripped.split("=", 1)
                    value = value.strip().strip('"').strip("'")
                    if key.strip():
                        self.env.setdefault(key.strip(), value)
        self.min_free_gb = float(min_free_gb)
        self.config = load_channel_config(channel, repo_root=self.repo_root)
        if self.mode == "smoke_test_60s":
            self.config = self.config.model_copy(update={
                "target_duration_minutes": 1.0,
                "shots_per_minute_min": 5,
                "shots_per_minute_max": 6,
            })
        self.router = self.services.get("router")
        self.voice_engine = self.services.get("voice_engine")
        self.vision_qa = self.services.get("vision_qa") or VisionDirectorQA()
        self.stock_engine = self.services.get("stock_engine")
        self.image_router = self.services.get("image_router")
        self.motion_studio = self.services.get("motion_studio") or BroadcastMotionStudio()
        self._dossier: Optional[ResearchDossier] = None
        self._script_package: Optional[dict[str, Any]] = None
        self._voice_tracks: dict[str, LanguageTrack] = {}
        self._timeline: Optional[MasterTimeline] = None
        self._api_stills_report: dict[str, Any] = {}

    def _get_router(self) -> Any:
        if self.router is None:
            self.router = FreeTierLLMRouter(env=self.env)
        return self.router

    def _get_voice_engine(self) -> DualLanguageVoiceEngine:
        if self.voice_engine is None:
            self.voice_engine = DualLanguageVoiceEngine()
        return self.voice_engine

    def _get_stock_engine(self) -> SmartStockEngine:
        if self.stock_engine is None:
            self.stock_engine = SmartStockEngine(repo_root=self.repo_root, env=self.env,
                vision_qa=self.vision_qa, router=self._get_router())
        return self.stock_engine

    def _get_image_router(self) -> FreeImageAPIRouter:
        if self.image_router is None:
            self.image_router = FreeImageAPIRouter(env=self.env, vision_qa=self.vision_qa,
                vision_router=self._get_router(), repo_root=self.repo_root)
        return self.image_router

    def _path(self, name: str) -> Path:
        return self.work_dir / name

    @staticmethod
    def _atomic_json(path: Path, payload: Any) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        temporary.replace(path)
        return path

    @staticmethod
    def _file_digest(path: Path) -> str:
        digest = hashlib.sha256()
        if path.is_file():
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
        elif path.is_dir():
            for item in sorted(p for p in path.rglob("*") if p.is_file()):
                digest.update(str(item.relative_to(path)).encode("utf-8"))
                with item.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(block)
        else:
            raise FileNotFoundError(path)
        return digest.hexdigest()

    def _stage_inputs_hash(self, stage: str) -> str:
        index = STAGES.index(stage)
        prior_markers = []
        for previous in STAGES[:index]:
            marker = self.work_dir / f".apex_stage_{previous}.json"
            if marker.is_file():
                try:
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    prior_markers.append({"stage": previous, "input_hash": data.get("input_hash"),
                        "output_hashes": data.get("output_hashes", {})})
                except (OSError, ValueError, TypeError):
                    prior_markers.append({"stage": previous, "invalid_marker": True})
        payload = {
            "stage": stage, "topic": self.topic, "channel": self.channel,
            "config": self.config.model_dump(mode="json"),
            "provider_presence": {key: bool(value.strip()) for key, value in self.env.items()
                if key.endswith(("_API_KEY", "_TOKEN", "_ID"))},
            "prior_markers": prior_markers,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _marker_path(self, stage: str) -> Path:
        return self.work_dir / f".apex_stage_{stage}.json"

    def _stage_complete(self, stage: str, input_hash: str) -> bool:
        marker = self._marker_path(stage)
        if not marker.is_file():
            return False
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("input_hash") != input_hash:
                return False
            for relative, digest in data.get("output_hashes", {}).items():
                output = self.work_dir / relative
                if not output.exists() or self._file_digest(output) != digest:
                    return False
            return bool(data.get("output_hashes"))
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def _mark_stage(self, stage: str, input_hash: str, outputs: list[Path]) -> None:
        hashes: dict[str, str] = {}
        for output in outputs:
            resolved = Path(output)
            if not resolved.exists():
                raise FileNotFoundError(f"Stage {stage} did not create required output: {resolved}")
            if resolved.name == "master_timeline.json":
                snapshot = self.work_dir / ".apex_checkpoints" / stage / "master_timeline.json"
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved, snapshot)
                resolved = snapshot
            relative = str(resolved.relative_to(self.work_dir))
            hashes[relative] = self._file_digest(resolved)
        self._atomic_json(self._marker_path(stage), {"stage": stage, "input_hash": input_hash,
            "output_hashes": hashes, "completed": True})

    def _preflight(self) -> list[Path]:
        secret_check = self.services.get("secret_check", assert_minimum_production_secrets)
        secret_check(env=self.env)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("Preflight requires ffmpeg on PATH.")
        usage = shutil.disk_usage(self.work_dir)
        free_gb = usage.free / (1024 ** 3)
        if free_gb < self.min_free_gb:
            raise RuntimeError(f"Preflight needs at least {self.min_free_gb:.1f} GB free disk; found {free_gb:.2f} GB.")
        output = self._atomic_json(self._path("preflight_report.json"), {
            "channel": self.channel, "topic": self.topic, "ffmpeg": ffmpeg,
            "free_disk_gb": round(free_gb, 2), "configured_providers": preflight_secrets_report(self.env),
        })
        return [output]

    def _research(self) -> list[Path]:
        fetcher = self.services.get("research_fetcher", fetch_live_research)
        dossier = fetcher(self.topic, http_client=self.services.get("research_http_client"))
        self._dossier = dossier if isinstance(dossier, ResearchDossier) else ResearchDossier.model_validate(dossier)
        output = self._atomic_json(self._path("research_dossier.json"), self._dossier.model_dump(mode="json"))
        return [output]

    def _load_dossier(self) -> ResearchDossier:
        if self._dossier is None:
            self._dossier = ResearchDossier.model_validate_json(self._path("research_dossier.json").read_text(encoding="utf-8"))
        return self._dossier

    def _script(self) -> list[Path]:
        engine = ScriptTournamentEngine(self._get_router())
        package = engine.run_script_tournament(self.topic, self.config, self._load_dossier())
        english_blocks = package.get("acts") or [part.strip() for part in re.split(r"\n\s*\n", package["script_en"]) if part.strip()]
        hindi_blocks: list[str] = []
        if "hi" in self.config.secondary_langs or self.config.primary_lang == "hi":
            hindi_blocks = engine.translate_to_natural_hindi(english_blocks, self.config)
        self._script_package = {**package, "english_blocks": english_blocks, "hindi_blocks": hindi_blocks}
        output = self._atomic_json(self._path("script_package.json"), self._script_package)
        return [output]

    def _load_script(self) -> dict[str, Any]:
        if self._script_package is None:
            self._script_package = json.loads(self._path("script_package.json").read_text(encoding="utf-8"))
        return self._script_package

    def _voice(self) -> list[Path]:
        package = self._load_script()
        engine = self._get_voice_engine()
        tracks: dict[str, LanguageTrack] = {}
        primary_lang = self.config.primary_lang
        primary_text = package["script_en"] if primary_lang == "en" else "\n\n".join(package["hindi_blocks"])
        tracks[primary_lang] = engine.synthesize_track(primary_text, primary_lang, self.config, self.work_dir / "audio")
        for language in self.config.secondary_langs:
            if language == primary_lang:
                continue
            translated = package.get("hindi_blocks", []) if language == "hi" else package.get("english_blocks", [])
            text_value = "\n\n".join(translated) if translated else package["script_en"]
            tracks[language] = engine.synthesize_track(text_value, language, self.config, self.work_dir / "audio")
        self._voice_tracks = tracks
        output = self._atomic_json(self._path("voice_package.json"), {key: value.model_dump(mode="json") for key, value in tracks.items()})
        return [output, self._path("audio")]

    def _load_tracks(self) -> dict[str, LanguageTrack]:
        if not self._voice_tracks:
            data = json.loads(self._path("voice_package.json").read_text(encoding="utf-8"))
            self._voice_tracks = {key: LanguageTrack.model_validate(value) for key, value in data.items()}
        return self._voice_tracks

    def _apply_smoke_test_timeline(self, timeline: MasterTimeline) -> MasterTimeline:
        """Build a one-minute five-engine validation timeline from real Phase A assets."""
        count = min(6, len(timeline.shots))
        if count < 5:
            raise RuntimeError(f"60-second smoke test needs at least five directed shots; found {count}.")
        engine_plan = [
            EngineType.STOCK_SEMANTIC,
            EngineType.MOTION_3D,
            EngineType.PARALLAX_25D,
            EngineType.HERO_I2V,
            EngineType.REUSABLE_ASSET,
        ]
        if count == 6:
            engine_plan.append(EngineType.PARALLAX_25D)
        seconds_per_shot = 60.0 / count
        scene_template = next(
            (shot.scene_prompt for shot in timeline.shots if shot.scene_prompt is not None),
            self.config.reusable_cta.master_prompt,
        )
        updated = []
        for index, shot in enumerate(timeline.shots[:count]):
            engine = engine_plan[index]
            update: dict[str, Any] = {
                "engine": engine,
                "start_sec": round(index * seconds_per_shot, 6),
                "end_sec": round((index + 1) * seconds_per_shot, 6),
                "asset_path": None,
                "fallback_engine": EngineType.PARALLAX_25D,
            }
            if engine == EngineType.STOCK_SEMANTIC:
                update["search_queries"] = shot.search_queries or [
                    f"{self.topic} documentary archival footage"
                ]
            elif engine == EngineType.MOTION_3D:
                update["motion_template"] = shot.motion_template or "title_card"
                update["motion_data"] = {
                    **shot.motion_data,
                    "title": self.topic,
                    "subtitle": shot.narration_en,
                }
            elif engine in {EngineType.PARALLAX_25D, EngineType.HERO_I2V}:
                prompt = shot.scene_prompt or scene_template
                if prompt is None:
                    raise RuntimeError(f"Smoke-test shot {shot.shot_id} has no valid cinema scene prompt.")
                update["scene_prompt"] = prompt
            elif engine == EngineType.REUSABLE_ASSET:
                update["reusable_asset_key"] = shot.reusable_asset_key or "cta_outro"
                update["mood"] = MoodTag.CTA
            if engine == EngineType.HERO_I2V:
                update["mood"] = MoodTag.CLIMAX
            updated.append(shot.model_copy(update=update))
        climax_start = 3 * seconds_per_shot
        return timeline.model_copy(update={
            "shots": updated,
            "climax_silence_window": {
                "start_sec": round(max(0.0, climax_start - 2.0), 6),
                "end_sec": round(climax_start, 6),
            },
        })

    def _direct(self) -> list[Path]:
        package = self._load_script()
        tracks = self._load_tracks()
        primary_track = tracks[self.config.primary_lang]
        shots = ScriptTournamentEngine(self._get_router()).direct_cinema_scenes(
            package["script_en"], package.get("hindi_blocks"), self.config, self._load_dossier(),
            force_custom_cta=bool(self.services.get("force_custom_cta", False)),
        )
        project_seed = re.sub(r"[^A-Za-z0-9_-]+", "_", self.topic[:30]).strip("_-")
        project_id = str(self.services.get("project_id") or project_seed or
            f"project_{hashlib.sha256(self.topic.encode('utf-8')).hexdigest()[:8]}")
        timeline = build_audio_first_timeline(
            project_id=project_id,
            topic=self.topic, config=self.config, primary_track=primary_track,
            secondary_tracks={key: value for key, value in tracks.items() if key != self.config.primary_lang},
            raw_shots=shots,
        )
        if self.mode == "smoke_test_60s":
            timeline = self._apply_smoke_test_timeline(timeline)
        self._timeline = timeline
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        return [output]

    def _load_timeline(self) -> MasterTimeline:
        if self._timeline is None:
            self._timeline = MasterTimeline.model_validate_json(self._path("master_timeline.json").read_text(encoding="utf-8"))
        return self._timeline

    def _stock(self) -> list[Path]:
        timeline = self._load_timeline()
        result = self._get_stock_engine().resolve_stock_shots(timeline.shots, timeline.visual_bible, self.work_dir)
        timeline.shots = result
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        return [output]

    def _api_stills(self) -> list[Path]:
        timeline = self._load_timeline()
        self._api_stills_report = self._get_image_router().generate_api_stills(timeline, self.work_dir, self.vision_qa)
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        report = self._atomic_json(self._path("api_stills_report.json"), self._api_stills_report)
        return [output, report]

    def _motion_gfx(self) -> list[Path]:
        timeline = self._load_timeline()
        motion_dir = self.work_dir / "motion"
        motion_dir.mkdir(parents=True, exist_ok=True)
        for shot in timeline.shots:
            if shot.engine == EngineType.MOTION_3D:
                rendered = self.motion_studio.render_motion_shot(shot, timeline.visual_bible,
                    motion_dir / f"{shot.shot_id}.mp4", self.repo_root / "assets" / "fonts")
                shot.asset_path = str(rendered)
            elif shot.engine == EngineType.REUSABLE_ASSET:
                if not (self.repo_root / Path(self.config.reusable_cta.master_clip_path)).is_file():
                    shot.motion_data = {**shot.motion_data, "needs_cta_master_build": True}
                else:
                    shot.asset_path = str(self.repo_root / Path(self.config.reusable_cta.master_clip_path))
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        return [output, motion_dir]

    def _safe_copy(self, source: Path, destination: Path, bundle: Path) -> Optional[Path]:
        source = Path(source)
        if not source.exists():
            return None
        if _is_secret_path(source):
            raise ValueError(f"Refusing to package secret-pattern path: {source}")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            for item in sorted(source.rglob("*")):
                if not item.is_file():
                    continue
                if _is_secret_path(item.relative_to(source)) or _is_secret_path(item):
                    raise ValueError(f"Refusing to package secret-pattern path: {item}")
                rel = item.relative_to(source)
                target = destination / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
            return destination
        shutil.copy2(source, destination)
        return destination

    def _package_kaggle(self) -> list[Path]:
        timeline = self._load_timeline()
        bundle = self._path("kaggle_bundle")
        if bundle.exists():
            shutil.rmtree(bundle)
        for folder in ("audio", "stock", "stills", "motion", "assets/sfx", "assets/music", "assets/luts", "assets/reusable"):
            (bundle / folder).mkdir(parents=True, exist_ok=True)
        path_map: dict[str, str] = {}
        for language, track in timeline.tracks.items():
            updated = track.model_copy(deep=True)
            for field, folder in (("audio_path", "audio"), ("subtitle_path", "audio")):
                original = getattr(updated, field)
                source = Path(original) if original else None
                if source is not None and not source.is_absolute():
                    source = self.work_dir / source if (self.work_dir / source).is_file() else self.repo_root / source
                if source is not None and source.is_file():
                    target = bundle / folder / f"{language}_{source.name}"
                    self._safe_copy(source, target, bundle)
                    setattr(updated, field, str(target.relative_to(bundle)))
                    if field == "subtitle_path":
                        ass_source = source.with_suffix(".ass")
                        if ass_source.is_file():
                            self._safe_copy(ass_source, bundle / "audio" / f"{language}_{ass_source.name}", bundle)
            timeline.tracks[language] = updated
        stills_report_path = self._path("api_stills_report.json")
        if not self._api_stills_report and stills_report_path.is_file():
            self._api_stills_report = json.loads(stills_report_path.read_text(encoding="utf-8"))
        for shot in timeline.shots:
            if not shot.asset_path:
                continue
            source = Path(shot.asset_path)
            if not source.is_absolute():
                source = self.work_dir / source if (self.work_dir / source).is_file() else self.repo_root / source
            if not source.is_file():
                continue
            if shot.engine == EngineType.STOCK_SEMANTIC:
                folder = "stock"
            elif shot.engine == EngineType.MOTION_3D:
                folder = "motion"
            elif shot.engine == EngineType.REUSABLE_ASSET:
                folder = "assets/reusable"
            else:
                folder = "stills"
            destination = bundle / folder / f"{shot.shot_id}_{source.name}"
            self._safe_copy(source, destination, bundle)
            shot.asset_path = str(destination.relative_to(bundle))
            path_map[shot.shot_id] = shot.asset_path

        for key, still_path in self._api_stills_report.get("stills", {}).items():
            if key == "cta_outro_master":
                source = Path(still_path)
                if source.is_file():
                    self._safe_copy(source, bundle / "assets" / "reusable" / "cta_outro_master_still.png", bundle)
            elif not any(shot.shot_id == key and shot.asset_path for shot in timeline.shots):
                source = Path(still_path)
                if source.is_file():
                    self._safe_copy(source, bundle / "stills" / f"{key}_{source.name}", bundle)

        optional_assets = [
            (self.repo_root / "assets" / "sfx", bundle / "assets" / "sfx"),
            (self.repo_root / "assets" / "ambience", bundle / "assets" / "ambience"),
            (self.repo_root / "assets" / "fonts", bundle / "assets" / "fonts"),
            (self.repo_root / "tools" / "sfx-kit", bundle / "tools" / "sfx-kit"),
            (self.repo_root / "vault" / "music", bundle / "assets" / "music"),
            (self.repo_root / self.config.visual_bible.lut_file, bundle / "assets" / "luts" / Path(self.config.visual_bible.lut_file).name),
            (self.repo_root / self.config.reusable_cta.master_clip_path,
             bundle / "assets" / "reusable" / Path(self.config.reusable_cta.master_clip_path).name),
        ]
        for source, destination in optional_assets:
            self._safe_copy(source, destination, bundle)
        config_file = bundle / "channel_config.json"
        self._atomic_json(config_file, self.config.model_dump(mode="json"))
        timeline_file = bundle / "master_timeline.json"
        self._atomic_json(timeline_file, timeline.model_dump(mode="json"))
        files = sorted(path for path in bundle.rglob("*") if path.is_file())
        manifest = {
            "schema_version": "1.0", "channel": self.channel, "topic": self.topic,
            "project_id": timeline.project_id, "mode": self.mode,
            "fix_shot_id": self.fix_shot_id,
            "files": [{"path": str(path.relative_to(bundle)), "sha256": self._file_digest(path),
                       "size_bytes": path.stat().st_size} for path in files],
            "shot_asset_paths": path_map,
            "pending_gpu_flux_shots": [shot.shot_id for shot in timeline.shots if shot.motion_data.get("needs_gpu_flux")],
            "needs_cta_master_build": any(shot.motion_data.get("needs_cta_master_build") for shot in timeline.shots),
        }
        copy_apex_source(self.repo_root, bundle)
        manifest["files"] = [{"path": str(path.relative_to(bundle)), "sha256": self._file_digest(path),
            "size_bytes": path.stat().st_size} for path in sorted(p for p in bundle.rglob("*") if p.is_file())]
        manifest_path = self._atomic_json(bundle / "bundle_manifest.json", manifest)
        assert_bundle_secret_free(bundle)
        return [bundle, manifest_path]

    def _stage_function(self, stage: str) -> Callable[[], list[Path]]:
        functions: dict[str, Callable[[], list[Path]]] = {
            "preflight": self._preflight, "research": self._research, "script": self._script,
            "voice": self._voice, "direct": self._direct, "stock": self._stock,
            "api_stills": self._api_stills, "motion_gfx": self._motion_gfx,
            "package_kaggle": self._package_kaggle,
        }
        return functions[stage]

    def run(self, *, from_stage: str = "preflight", force: bool = False, dry_run: bool = False) -> dict[str, Any]:
        if from_stage not in STAGES:
            raise ValueError(f"from_stage must be one of: {', '.join(STAGES)}")
        if dry_run:
            return {"dry_run": True, "channel": self.channel, "topic": self.topic,
                    "stages": list(STAGES[STAGES.index(from_stage):]), "work_dir": str(self.work_dir)}
        start = STAGES.index(from_stage)
        results: list[dict[str, Any]] = []
        for index, stage in enumerate(STAGES):
            input_hash = self._stage_inputs_hash(stage)
            if index < start:
                if not self._stage_complete(stage, input_hash):
                    raise RuntimeError(f"Cannot resume from {from_stage}: prior stage {stage!r} is missing, stale, or incomplete.")
                results.append({"stage": stage, "status": "reused-prerequisite"})
                continue
            if not force and self._stage_complete(stage, input_hash):
                results.append({"stage": stage, "status": "skipped-cache"})
                continue
            outputs = self._stage_function(stage)()
            self._mark_stage(stage, input_hash, outputs)
            results.append({"stage": stage, "status": "completed", "outputs": [str(p) for p in outputs]})
        return {"dry_run": False, "channel": self.channel, "topic": self.topic, "mode": self.mode,
                "work_dir": str(self.work_dir), "stages": results,
                "kaggle_bundle": str(self.work_dir / "kaggle_bundle")}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="APEX Stage A resumable documentary production runner.")
    parser.add_argument("--channel", default="swc_documentary")
    parser.add_argument("--topic", default="AUTO")
    parser.add_argument("--work-dir", default="working/apex")
    parser.add_argument("--from-stage", choices=STAGES, default="preflight")
    parser.add_argument("--mode", choices=("full_production", "smoke_test_60s", "fix_shot_only"),
        default="full_production")
    parser.add_argument("--fix-shot-id", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--force-custom-cta", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        repo_root = Path(__file__).resolve().parents[2]
        from apex.core.config_loader import load_channel_config
        from apex.core.topic_manager import mark_topic_used, resolve_topic
        channel_config = load_channel_config(args.channel, repo_root=repo_root)
        work_dir = Path(args.work_dir)
        if args.mode == "fix_shot_only":
            if not args.fix_shot_id:
                raise ValueError("--fix-shot-id is required when --mode=fix_shot_only.")
            existing_timeline = work_dir / "master_timeline.json"
            if not existing_timeline.is_file():
                raise FileNotFoundError("fix_shot_only requires a previous Phase A master_timeline.json in --work-dir.")
            stored_timeline = MasterTimeline.model_validate_json(existing_timeline.read_text(encoding="utf-8"))
            if stored_timeline.channel_id != args.channel:
                raise ValueError("Stored timeline channel_id does not match --channel.")
            selected_topic = stored_timeline.topic
        else:
            selected_topic, _was_auto = resolve_topic(
                args.topic, repo_root / "channels" / args.channel, channel_config.niche
            )
        runner = PhaseARunner(selected_topic, channel=args.channel, work_dir=work_dir,
            repo_root=repo_root, mode=args.mode, fix_shot_id=args.fix_shot_id,
            services={"force_custom_cta": args.force_custom_cta})
        from_stage = "package_kaggle" if args.mode == "fix_shot_only" else args.from_stage
        result = runner.run(from_stage=from_stage,
            force=(args.force or args.mode == "fix_shot_only"), dry_run=args.dry_run)
        if not args.dry_run and args.mode != "fix_shot_only":
            bundle_manifest = json.loads((Path(result["kaggle_bundle"]) / "bundle_manifest.json").read_text(encoding="utf-8"))
            mark_topic_used(repo_root / "channels" / args.channel, selected_topic,
                bundle_manifest["project_id"])
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"APEX Phase A failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
''),
)


def _is_secret_path(path: Path) -> bool:
    names = [part for part in path.parts]
    for name in names:
        if name.casefold() == "secrets_registry.py":
            continue
        if name.casefold() in {".env", "client_secret.json", "youtube_token.pickle", "token.pickle"}:
            return True
        if Path(name).suffix.casefold() in {".pem", ".p12", ".pfx", ".key"}:
            return True
        if SECRET_NAME_PATTERN.search(name):
            return True
    return False


def assert_bundle_secret_free(bundle_dir: Path) -> bool:
    """Raise before release if a bundle filename or text payload resembles a credential."""
    root = Path(bundle_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Kaggle bundle directory does not exist: {root}")
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if _is_secret_path(Path(path.relative_to(root))):
            raise ValueError(f"Secret-bearing filename is forbidden in Kaggle bundle: {path.relative_to(root)}")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"Could not inspect bundle file {path}: {exc}") from exc
        if b"\x00" in data[:4096]:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if path.suffix.casefold() == ".json":
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            def inspect_keys(value: Any) -> bool:
                if isinstance(value, dict):
                    for key, child in value.items():
                        normalized = str(key).casefold().replace("-", "_")
                        if re.search(r"(?:api_key|access_token|refresh_token|secret|password|credential|private_key)", normalized):
                            if child not in (None, "", [], {}):
                                return True
                        if inspect_keys(child):
                            return True
                elif isinstance(value, list):
                    return any(inspect_keys(child) for child in value)
                return False
            if parsed is not None and inspect_keys(parsed):
                raise ValueError(f"Credential-bearing JSON key found in Kaggle bundle file: {path.relative_to(root)}")
        for pattern in SECRET_VALUE_PATTERNS:
            if pattern.search(text):
                raise ValueError(f"Secret-like token or credential assignment found in Kaggle bundle file: {path.relative_to(root)}")
    return True


def copy_apex_source(repo_root: Path, bundle_dir: Path) -> Path:
    """Copy the pure-Python APEX package into a bundle, excluding tests and credential files."""
    source = Path(repo_root).resolve() / "apex"
    destination = Path(bundle_dir).resolve() / "apex_src" / "apex"
    if not source.is_dir():
        raise FileNotFoundError(f"APEX source package was not found: {source}")
    if destination.exists():
        shutil.rmtree(destination)
    copied = 0
    for item in sorted(source.rglob("*.py")):
        relative = item.relative_to(source)
        if "__pycache__" in relative.parts or "tests" in relative.parts or item.suffix in {".pyc", ".pyo"}:
            continue
        if _is_secret_path(relative):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        copied += 1
    if copied < 1 or not (destination / "__init__.py").is_file():
        raise RuntimeError("APEX source package copy is incomplete.")
    return destination


class PhaseARunner:
    """Resumable Phase A orchestration with deterministic stage-input/output checkpoints."""

    def __init__(self, topic: str, *, channel: str = "swc_documentary", work_dir: Path = Path("working/apex"),
                 repo_root: Optional[Path] = None, services: Optional[dict[str, Any]] = None,
                 env: Optional[dict[str, str]] = None, min_free_gb: float = 2.0,
                 mode: str = "full_production", fix_shot_id: str = "") -> None:
        if mode not in {"full_production", "smoke_test_60s", "fix_shot_only"}:
            raise ValueError("mode must be full_production, smoke_test_60s, or fix_shot_only.")
        self.mode = mode
        self.fix_shot_id = str(fix_shot_id).strip()
        self.topic = str(topic).strip()
        if len(self.topic) < 3:
            raise ValueError("topic must contain at least three characters.")
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
        self.work_dir = Path(work_dir).resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.channel = channel
        self.services = dict(services or {})
        self.env = dict(os.environ if env is None else env)
        if env is None:
            env_file = self.repo_root / "config" / ".env"
            if env_file.is_file():
                for line in env_file.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#") or "=" not in stripped:
                        continue
                    key, value = stripped.split("=", 1)
                    value = value.strip().strip('"').strip("'")
                    if key.strip():
                        self.env.setdefault(key.strip(), value)
        self.min_free_gb = float(min_free_gb)
        self.config = load_channel_config(channel, repo_root=self.repo_root)
        if self.mode == "smoke_test_60s":
            self.config = self.config.model_copy(update={
                "target_duration_minutes": 1.0,
                "shots_per_minute_min": 5,
                "shots_per_minute_max": 6,
            })
        self.router = self.services.get("router")
        self.voice_engine = self.services.get("voice_engine")
        self.vision_qa = self.services.get("vision_qa") or VisionDirectorQA()
        self.stock_engine = self.services.get("stock_engine")
        self.image_router = self.services.get("image_router")
        self.motion_studio = self.services.get("motion_studio") or BroadcastMotionStudio()
        self._dossier: Optional[ResearchDossier] = None
        self._script_package: Optional[dict[str, Any]] = None
        self._voice_tracks: dict[str, LanguageTrack] = {}
        self._timeline: Optional[MasterTimeline] = None
        self._api_stills_report: dict[str, Any] = {}

    def _get_router(self) -> Any:
        if self.router is None:
            self.router = FreeTierLLMRouter(env=self.env)
        return self.router

    def _get_voice_engine(self) -> DualLanguageVoiceEngine:
        if self.voice_engine is None:
            self.voice_engine = DualLanguageVoiceEngine()
        return self.voice_engine

    def _get_stock_engine(self) -> SmartStockEngine:
        if self.stock_engine is None:
            self.stock_engine = SmartStockEngine(repo_root=self.repo_root, env=self.env,
                vision_qa=self.vision_qa, router=self._get_router())
        return self.stock_engine

    def _get_image_router(self) -> FreeImageAPIRouter:
        if self.image_router is None:
            self.image_router = FreeImageAPIRouter(env=self.env, vision_qa=self.vision_qa,
                vision_router=self._get_router(), repo_root=self.repo_root)
        return self.image_router

    def _path(self, name: str) -> Path:
        return self.work_dir / name

    @staticmethod
    def _atomic_json(path: Path, payload: Any) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        temporary.replace(path)
        return path

    @staticmethod
    def _file_digest(path: Path) -> str:
        digest = hashlib.sha256()
        if path.is_file():
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
        elif path.is_dir():
            for item in sorted(p for p in path.rglob("*") if p.is_file()):
                digest.update(str(item.relative_to(path)).encode("utf-8"))
                with item.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(block)
        else:
            raise FileNotFoundError(path)
        return digest.hexdigest()

    def _stage_inputs_hash(self, stage: str) -> str:
        index = STAGES.index(stage)
        prior_markers = []
        for previous in STAGES[:index]:
            marker = self.work_dir / f".apex_stage_{previous}.json"
            if marker.is_file():
                try:
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    prior_markers.append({"stage": previous, "input_hash": data.get("input_hash"),
                        "output_hashes": data.get("output_hashes", {})})
                except (OSError, ValueError, TypeError):
                    prior_markers.append({"stage": previous, "invalid_marker": True})
        payload = {
            "stage": stage, "topic": self.topic, "channel": self.channel,
            "config": self.config.model_dump(mode="json"),
            "provider_presence": {key: bool(value.strip()) for key, value in self.env.items()
                if key.endswith(("_API_KEY", "_TOKEN", "_ID"))},
            "prior_markers": prior_markers,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _marker_path(self, stage: str) -> Path:
        return self.work_dir / f".apex_stage_{stage}.json"

    def _stage_complete(self, stage: str, input_hash: str) -> bool:
        marker = self._marker_path(stage)
        if not marker.is_file():
            return False
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("input_hash") != input_hash:
                return False
            for relative, digest in data.get("output_hashes", {}).items():
                output = self.work_dir / relative
                if not output.exists() or self._file_digest(output) != digest:
                    return False
            return bool(data.get("output_hashes"))
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def _mark_stage(self, stage: str, input_hash: str, outputs: list[Path]) -> None:
        hashes: dict[str, str] = {}
        for output in outputs:
            resolved = Path(output)
            if not resolved.exists():
                raise FileNotFoundError(f"Stage {stage} did not create required output: {resolved}")
            if resolved.name == "master_timeline.json":
                snapshot = self.work_dir / ".apex_checkpoints" / stage / "master_timeline.json"
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved, snapshot)
                resolved = snapshot
            relative = str(resolved.relative_to(self.work_dir))
            hashes[relative] = self._file_digest(resolved)
        self._atomic_json(self._marker_path(stage), {"stage": stage, "input_hash": input_hash,
            "output_hashes": hashes, "completed": True})

    def _preflight(self) -> list[Path]:
        secret_check = self.services.get("secret_check", assert_minimum_production_secrets)
        secret_check(env=self.env)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("Preflight requires ffmpeg on PATH.")
        usage = shutil.disk_usage(self.work_dir)
        free_gb = usage.free / (1024 ** 3)
        if free_gb < self.min_free_gb:
            raise RuntimeError(f"Preflight needs at least {self.min_free_gb:.1f} GB free disk; found {free_gb:.2f} GB.")
        output = self._atomic_json(self._path("preflight_report.json"), {
            "channel": self.channel, "topic": self.topic, "ffmpeg": ffmpeg,
            "free_disk_gb": round(free_gb, 2), "configured_providers": preflight_secrets_report(self.env),
        })
        return [output]

    def _research(self) -> list[Path]:
        fetcher = self.services.get("research_fetcher", fetch_live_research)
        dossier = fetcher(self.topic, http_client=self.services.get("research_http_client"))
        self._dossier = dossier if isinstance(dossier, ResearchDossier) else ResearchDossier.model_validate(dossier)
        output = self._atomic_json(self._path("research_dossier.json"), self._dossier.model_dump(mode="json"))
        return [output]

    def _load_dossier(self) -> ResearchDossier:
        if self._dossier is None:
            self._dossier = ResearchDossier.model_validate_json(self._path("research_dossier.json").read_text(encoding="utf-8"))
        return self._dossier

    def _script(self) -> list[Path]:
        engine = ScriptTournamentEngine(self._get_router())
        package = engine.run_script_tournament(self.topic, self.config, self._load_dossier())
        english_blocks = package.get("acts") or [part.strip() for part in re.split(r"\n\s*\n", package["script_en"]) if part.strip()]
        hindi_blocks: list[str] = []
        if "hi" in self.config.secondary_langs or self.config.primary_lang == "hi":
            hindi_blocks = engine.translate_to_natural_hindi(english_blocks, self.config)
        self._script_package = {**package, "english_blocks": english_blocks, "hindi_blocks": hindi_blocks}
        output = self._atomic_json(self._path("script_package.json"), self._script_package)
        return [output]

    def _load_script(self) -> dict[str, Any]:
        if self._script_package is None:
            self._script_package = json.loads(self._path("script_package.json").read_text(encoding="utf-8"))
        return self._script_package

    def _voice(self) -> list[Path]:
        package = self._load_script()
        engine = self._get_voice_engine()
        tracks: dict[str, LanguageTrack] = {}
        primary_lang = self.config.primary_lang
        primary_text = package["script_en"] if primary_lang == "en" else "\n\n".join(package["hindi_blocks"])
        tracks[primary_lang] = engine.synthesize_track(primary_text, primary_lang, self.config, self.work_dir / "audio")
        for language in self.config.secondary_langs:
            if language == primary_lang:
                continue
            translated = package.get("hindi_blocks", []) if language == "hi" else package.get("english_blocks", [])
            text_value = "\n\n".join(translated) if translated else package["script_en"]
            tracks[language] = engine.synthesize_track(text_value, language, self.config, self.work_dir / "audio")
        self._voice_tracks = tracks
        output = self._atomic_json(self._path("voice_package.json"), {key: value.model_dump(mode="json") for key, value in tracks.items()})
        return [output, self._path("audio")]

    def _load_tracks(self) -> dict[str, LanguageTrack]:
        if not self._voice_tracks:
            data = json.loads(self._path("voice_package.json").read_text(encoding="utf-8"))
            self._voice_tracks = {key: LanguageTrack.model_validate(value) for key, value in data.items()}
        return self._voice_tracks

    def _apply_smoke_test_timeline(self, timeline: MasterTimeline) -> MasterTimeline:
        """Build a one-minute five-engine validation timeline from real Phase A assets."""
        count = min(6, len(timeline.shots))
        if count < 5:
            raise RuntimeError(f"60-second smoke test needs at least five directed shots; found {count}.")
        engine_plan = [
            EngineType.STOCK_SEMANTIC,
            EngineType.MOTION_3D,
            EngineType.PARALLAX_25D,
            EngineType.HERO_I2V,
            EngineType.REUSABLE_ASSET,
        ]
        if count == 6:
            engine_plan.append(EngineType.PARALLAX_25D)
        seconds_per_shot = 60.0 / count
        scene_template = next(
            (shot.scene_prompt for shot in timeline.shots if shot.scene_prompt is not None),
            self.config.reusable_cta.master_prompt,
        )
        updated = []
        for index, shot in enumerate(timeline.shots[:count]):
            engine = engine_plan[index]
            update: dict[str, Any] = {
                "engine": engine,
                "start_sec": round(index * seconds_per_shot, 6),
                "end_sec": round((index + 1) * seconds_per_shot, 6),
                "asset_path": None,
                "fallback_engine": EngineType.PARALLAX_25D,
            }
            if engine == EngineType.STOCK_SEMANTIC:
                update["search_queries"] = shot.search_queries or [
                    f"{self.topic} documentary archival footage"
                ]
            elif engine == EngineType.MOTION_3D:
                update["motion_template"] = shot.motion_template or "title_card"
                update["motion_data"] = {
                    **shot.motion_data,
                    "title": self.topic,
                    "subtitle": shot.narration_en,
                }
            elif engine in {EngineType.PARALLAX_25D, EngineType.HERO_I2V}:
                prompt = shot.scene_prompt or scene_template
                if prompt is None:
                    raise RuntimeError(f"Smoke-test shot {shot.shot_id} has no valid cinema scene prompt.")
                update["scene_prompt"] = prompt
            elif engine == EngineType.REUSABLE_ASSET:
                update["reusable_asset_key"] = shot.reusable_asset_key or "cta_outro"
                update["mood"] = MoodTag.CTA
            if engine == EngineType.HERO_I2V:
                update["mood"] = MoodTag.CLIMAX
            updated.append(shot.model_copy(update=update))
        climax_start = 3 * seconds_per_shot
        return timeline.model_copy(update={
            "shots": updated,
            "climax_silence_window": {
                "start_sec": round(max(0.0, climax_start - 2.0), 6),
                "end_sec": round(climax_start, 6),
            },
        })

    def _direct(self) -> list[Path]:
        package = self._load_script()
        tracks = self._load_tracks()
        primary_track = tracks[self.config.primary_lang]
        shots = ScriptTournamentEngine(self._get_router()).direct_cinema_scenes(
            package["script_en"], package.get("hindi_blocks"), self.config, self._load_dossier(),
            force_custom_cta=bool(self.services.get("force_custom_cta", False)),
        )
        project_seed = re.sub(r"[^A-Za-z0-9_-]+", "_", self.topic[:30]).strip("_-")
        project_id = str(self.services.get("project_id") or project_seed or
            f"project_{hashlib.sha256(self.topic.encode('utf-8')).hexdigest()[:8]}")
        timeline = build_audio_first_timeline(
            project_id=project_id,
            topic=self.topic, config=self.config, primary_track=primary_track,
            secondary_tracks={key: value for key, value in tracks.items() if key != self.config.primary_lang},
            raw_shots=shots,
        )
        if self.mode == "smoke_test_60s":
            timeline = self._apply_smoke_test_timeline(timeline)
        self._timeline = timeline
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        return [output]

    def _load_timeline(self) -> MasterTimeline:
        if self._timeline is None:
            self._timeline = MasterTimeline.model_validate_json(self._path("master_timeline.json").read_text(encoding="utf-8"))
        return self._timeline

    def _stock(self) -> list[Path]:
        timeline = self._load_timeline()
        result = self._get_stock_engine().resolve_stock_shots(timeline.shots, timeline.visual_bible, self.work_dir)
        timeline.shots = result
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        return [output]

    def _api_stills(self) -> list[Path]:
        timeline = self._load_timeline()
        self._api_stills_report = self._get_image_router().generate_api_stills(timeline, self.work_dir, self.vision_qa)
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        report = self._atomic_json(self._path("api_stills_report.json"), self._api_stills_report)
        return [output, report]

    def _motion_gfx(self) -> list[Path]:
        timeline = self._load_timeline()
        motion_dir = self.work_dir / "motion"
        motion_dir.mkdir(parents=True, exist_ok=True)
        for shot in timeline.shots:
            if shot.engine == EngineType.MOTION_3D:
                rendered = self.motion_studio.render_motion_shot(shot, timeline.visual_bible,
                    motion_dir / f"{shot.shot_id}.mp4", self.repo_root / "assets" / "fonts")
                shot.asset_path = str(rendered)
            elif shot.engine == EngineType.REUSABLE_ASSET:
                if not (self.repo_root / Path(self.config.reusable_cta.master_clip_path)).is_file():
                    shot.motion_data = {**shot.motion_data, "needs_cta_master_build": True}
                else:
                    shot.asset_path = str(self.repo_root / Path(self.config.reusable_cta.master_clip_path))
        output = save_master_timeline(timeline, self._path("master_timeline.json"))
        return [output, motion_dir]

    def _safe_copy(self, source: Path, destination: Path, bundle: Path) -> Optional[Path]:
        source = Path(source)
        if not source.exists():
            return None
        if _is_secret_path(source):
            raise ValueError(f"Refusing to package secret-pattern path: {source}")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            for item in sorted(source.rglob("*")):
                if not item.is_file():
                    continue
                if _is_secret_path(item.relative_to(source)) or _is_secret_path(item):
                    raise ValueError(f"Refusing to package secret-pattern path: {item}")
                rel = item.relative_to(source)
                target = destination / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
            return destination
        shutil.copy2(source, destination)
        return destination

    def _package_kaggle(self) -> list[Path]:
        timeline = self._load_timeline()
        bundle = self._path("kaggle_bundle")
        if bundle.exists():
            shutil.rmtree(bundle)
        for folder in ("audio", "stock", "stills", "motion", "assets/sfx", "assets/music", "assets/luts", "assets/reusable"):
            (bundle / folder).mkdir(parents=True, exist_ok=True)
        path_map: dict[str, str] = {}
        for language, track in timeline.tracks.items():
            updated = track.model_copy(deep=True)
            for field, folder in (("audio_path", "audio"), ("subtitle_path", "audio")):
                original = getattr(updated, field)
                source = Path(original) if original else None
                if source is not None and not source.is_absolute():
                    source = self.work_dir / source if (self.work_dir / source).is_file() else self.repo_root / source
                if source is not None and source.is_file():
                    target = bundle / folder / f"{language}_{source.name}"
                    self._safe_copy(source, target, bundle)
                    setattr(updated, field, str(target.relative_to(bundle)))
                    if field == "subtitle_path":
                        ass_source = source.with_suffix(".ass")
                        if ass_source.is_file():
                            self._safe_copy(ass_source, bundle / "audio" / f"{language}_{ass_source.name}", bundle)
            timeline.tracks[language] = updated
        stills_report_path = self._path("api_stills_report.json")
        if not self._api_stills_report and stills_report_path.is_file():
            self._api_stills_report = json.loads(stills_report_path.read_text(encoding="utf-8"))
        for shot in timeline.shots:
            if not shot.asset_path:
                continue
            source = Path(shot.asset_path)
            if not source.is_absolute():
                source = self.work_dir / source if (self.work_dir / source).is_file() else self.repo_root / source
            if not source.is_file():
                continue
            if shot.engine == EngineType.STOCK_SEMANTIC:
                folder = "stock"
            elif shot.engine == EngineType.MOTION_3D:
                folder = "motion"
            elif shot.engine == EngineType.REUSABLE_ASSET:
                folder = "assets/reusable"
            else:
                folder = "stills"
            destination = bundle / folder / f"{shot.shot_id}_{source.name}"
            self._safe_copy(source, destination, bundle)
            shot.asset_path = str(destination.relative_to(bundle))
            path_map[shot.shot_id] = shot.asset_path

        for key, still_path in self._api_stills_report.get("stills", {}).items():
            if key == "cta_outro_master":
                source = Path(still_path)
                if source.is_file():
                    self._safe_copy(source, bundle / "assets" / "reusable" / "cta_outro_master_still.png", bundle)
            elif not any(shot.shot_id == key and shot.asset_path for shot in timeline.shots):
                source = Path(still_path)
                if source.is_file():
                    self._safe_copy(source, bundle / "stills" / f"{key}_{source.name}", bundle)

        optional_assets = [
            (self.repo_root / "assets" / "sfx", bundle / "assets" / "sfx"),
            (self.repo_root / "assets" / "ambience", bundle / "assets" / "ambience"),
            (self.repo_root / "assets" / "fonts", bundle / "assets" / "fonts"),
            (self.repo_root / "tools" / "sfx-kit", bundle / "tools" / "sfx-kit"),
            (self.repo_root / "vault" / "music", bundle / "assets" / "music"),
            (self.repo_root / self.config.visual_bible.lut_file, bundle / "assets" / "luts" / Path(self.config.visual_bible.lut_file).name),
            (self.repo_root / self.config.reusable_cta.master_clip_path,
             bundle / "assets" / "reusable" / Path(self.config.reusable_cta.master_clip_path).name),
        ]
        for source, destination in optional_assets:
            self._safe_copy(source, destination, bundle)
        config_file = bundle / "channel_config.json"
        self._atomic_json(config_file, self.config.model_dump(mode="json"))
        timeline_file = bundle / "master_timeline.json"
        self._atomic_json(timeline_file, timeline.model_dump(mode="json"))
        files = sorted(path for path in bundle.rglob("*") if path.is_file())
        manifest = {
            "schema_version": "1.0", "channel": self.channel, "topic": self.topic,
            "project_id": timeline.project_id, "mode": self.mode,
            "fix_shot_id": self.fix_shot_id,
            "files": [{"path": str(path.relative_to(bundle)), "sha256": self._file_digest(path),
                       "size_bytes": path.stat().st_size} for path in files],
            "shot_asset_paths": path_map,
            "pending_gpu_flux_shots": [shot.shot_id for shot in timeline.shots if shot.motion_data.get("needs_gpu_flux")],
            "needs_cta_master_build": any(shot.motion_data.get("needs_cta_master_build") for shot in timeline.shots),
        }
        copy_apex_source(self.repo_root, bundle)
        manifest["files"] = [{"path": str(path.relative_to(bundle)), "sha256": self._file_digest(path),
            "size_bytes": path.stat().st_size} for path in sorted(p for p in bundle.rglob("*") if p.is_file())]
        manifest_path = self._atomic_json(bundle / "bundle_manifest.json", manifest)
        assert_bundle_secret_free(bundle)
        return [bundle, manifest_path]

    def _stage_function(self, stage: str) -> Callable[[], list[Path]]:
        functions: dict[str, Callable[[], list[Path]]] = {
            "preflight": self._preflight, "research": self._research, "script": self._script,
            "voice": self._voice, "direct": self._direct, "stock": self._stock,
            "api_stills": self._api_stills, "motion_gfx": self._motion_gfx,
            "package_kaggle": self._package_kaggle,
        }
        return functions[stage]

    def run(self, *, from_stage: str = "preflight", force: bool = False, dry_run: bool = False) -> dict[str, Any]:
        if from_stage not in STAGES:
            raise ValueError(f"from_stage must be one of: {', '.join(STAGES)}")
        if dry_run:
            return {"dry_run": True, "channel": self.channel, "topic": self.topic,
                    "stages": list(STAGES[STAGES.index(from_stage):]), "work_dir": str(self.work_dir)}
        start = STAGES.index(from_stage)
        results: list[dict[str, Any]] = []
        for index, stage in enumerate(STAGES):
            input_hash = self._stage_inputs_hash(stage)
            if index < start:
                if not self._stage_complete(stage, input_hash):
                    raise RuntimeError(f"Cannot resume from {from_stage}: prior stage {stage!r} is missing, stale, or incomplete.")
                results.append({"stage": stage, "status": "reused-prerequisite"})
                continue
            if not force and self._stage_complete(stage, input_hash):
                results.append({"stage": stage, "status": "skipped-cache"})
                continue
            outputs = self._stage_function(stage)()
            self._mark_stage(stage, input_hash, outputs)
            results.append({"stage": stage, "status": "completed", "outputs": [str(p) for p in outputs]})
        return {"dry_run": False, "channel": self.channel, "topic": self.topic, "mode": self.mode,
                "work_dir": str(self.work_dir), "stages": results,
                "kaggle_bundle": str(self.work_dir / "kaggle_bundle")}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="APEX Stage A resumable documentary production runner.")
    parser.add_argument("--channel", default="swc_documentary")
    parser.add_argument("--topic", default="AUTO")
    parser.add_argument("--work-dir", default="working/apex")
    parser.add_argument("--from-stage", choices=STAGES, default="preflight")
    parser.add_argument("--mode", choices=("full_production", "smoke_test_60s", "fix_shot_only"),
        default="full_production")
    parser.add_argument("--fix-shot-id", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--force-custom-cta", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        repo_root = Path(__file__).resolve().parents[2]
        from apex.core.config_loader import load_channel_config
        from apex.core.topic_manager import mark_topic_used, resolve_topic
        channel_config = load_channel_config(args.channel, repo_root=repo_root)
        work_dir = Path(args.work_dir)
        if args.mode == "fix_shot_only":
            if not args.fix_shot_id:
                raise ValueError("--fix-shot-id is required when --mode=fix_shot_only.")
            existing_timeline = work_dir / "master_timeline.json"
            if not existing_timeline.is_file():
                raise FileNotFoundError("fix_shot_only requires a previous Phase A master_timeline.json in --work-dir.")
            stored_timeline = MasterTimeline.model_validate_json(existing_timeline.read_text(encoding="utf-8"))
            if stored_timeline.channel_id != args.channel:
                raise ValueError("Stored timeline channel_id does not match --channel.")
            selected_topic = stored_timeline.topic
        else:
            selected_topic, _was_auto = resolve_topic(
                args.topic, repo_root / "channels" / args.channel, channel_config.niche
            )
        runner = PhaseARunner(selected_topic, channel=args.channel, work_dir=work_dir,
            repo_root=repo_root, mode=args.mode, fix_shot_id=args.fix_shot_id,
            services={"force_custom_cta": args.force_custom_cta})
        from_stage = "package_kaggle" if args.mode == "fix_shot_only" else args.from_stage
        result = runner.run(from_stage=from_stage,
            force=(args.force or args.mode == "fix_shot_only"), dry_run=args.dry_run)
        if not args.dry_run and args.mode != "fix_shot_only":
            bundle_manifest = json.loads((Path(result["kaggle_bundle"]) / "bundle_manifest.json").read_text(encoding="utf-8"))
            mark_topic_used(repo_root / "channels" / args.channel, selected_topic,
                bundle_manifest["project_id"])
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"APEX Phase A failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
