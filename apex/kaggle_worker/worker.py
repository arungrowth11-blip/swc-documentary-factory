from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from apex.core.quality_gate import MasterQualityGate
from apex.core.schema import ChannelConfig, EngineType, MasterTimeline
from apex.kaggle_worker.checkpoint_store import ShotCheckpointStore
from apex.providers.renderer.cinema_renderer import CinemaFinishingEngine
from apex.kaggle_worker.cta_builder import resolve_reusable_cta


def _resolve_bundle_path(value: Optional[str], bundle_dir: Path) -> Optional[Path]:
    if not value:
        return None
    path = Path(value)
    candidates = [path] if path.is_absolute() else [Path(bundle_dir) / path, Path(bundle_dir) / "assets" / path]
    return next((candidate for candidate in candidates if candidate.is_file() and candidate.stat().st_size > 0), None)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _shot_input_hash(shot: Any, bundle_dir: Path) -> str:
    payload = shot.model_dump(mode="json")
    asset = _resolve_bundle_path(shot.asset_path, bundle_dir)
    if asset is not None:
        payload["source_sha256"] = _sha256(asset)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _run_child(command: list[str], *, cwd: Path, timeout: int) -> tuple[int, str, str]:
    completed = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True,
        check=False, timeout=timeout)
    return completed.returncode, completed.stdout, completed.stderr


def _read_child_json(stdout: str) -> dict[str, Any]:
    for index, character in enumerate(stdout):
        if character == "{":
            try:
                value, _ = json.JSONDecoder().raw_decode(stdout[index:])
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    return {}


class KaggleCinemaWorker:
    """Resumable per-shot GPU worker; every model runs in a separate Python process."""

    def __init__(self, bundle_dir: Path, out_dir: Path, *, cpu_test_mode: bool = False,
                 repo_root: Optional[Path] = None) -> None:
        self.bundle_dir = Path(bundle_dir).resolve()
        self.out_dir = Path(out_dir).resolve()
        self.work_dir = self.out_dir / "apex_work"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.cpu_test_mode = bool(cpu_test_mode)
        self.repo_root = Path(repo_root).resolve() if repo_root else Path.cwd().resolve()
        self.timeline_path = self.bundle_dir / "master_timeline.json"
        self.config_path = self.bundle_dir / "channel_config.json"
        if not self.timeline_path.is_file() or not self.config_path.is_file():
            raise FileNotFoundError("Kaggle bundle must contain master_timeline.json and channel_config.json.")
        self.timeline = MasterTimeline.model_validate_json(self.timeline_path.read_text(encoding="utf-8"))
        self.config = ChannelConfig.model_validate_json(self.config_path.read_text(encoding="utf-8"))
        if self.timeline.channel_id != self.config.channel_id:
            raise ValueError("Bundle timeline and channel config IDs do not match.")
        self.checkpoints = ShotCheckpointStore(self.work_dir)
        self.finisher = CinemaFinishingEngine()
        self.quality_gate = MasterQualityGate()
        self.lut_path = self.finisher.resolve_lut_file(
            self.config, [self.bundle_dir, self.bundle_dir / "assets", self.repo_root], self.work_dir
        )

    def _make_flux_timeline(self, shot_ids: set[str]) -> Path:
        copy = self.timeline.model_copy(deep=True)
        for shot in copy.shots:
            if shot.shot_id not in shot_ids:
                shot.motion_data = {**shot.motion_data, "needs_gpu_flux": False}
            else:
                shot.motion_data = {**shot.motion_data, "needs_gpu_flux": True}
                shot.asset_path = None
        path = self.work_dir / "flux_pending_timeline.json"
        path.write_text(copy.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return path

    def _run_flux_subprocess(self, pending_ids: set[str]) -> dict[str, Any]:
        if not pending_ids:
            return {}
        pending_timeline = self._make_flux_timeline(pending_ids)
        still_dir = self.work_dir / "stills"
        command = [sys.executable, "-m", "apex.kaggle_worker.flux_local_nf4",
            "--timeline", str(pending_timeline), "--config", str(self.config_path),
            "--bundle-dir", str(self.bundle_dir), "--out-dir", str(still_dir)]
        if self.cpu_test_mode:
            command.append("--mock-render")
        code, stdout, stderr = _run_child(command, cwd=self.repo_root, timeout=3600)
        report = _read_child_json(stdout)
        if code != 0:
            raise RuntimeError(f"Isolated FLUX still subprocess failed (exit={code}): {stderr[-1600:]} {stdout[-800:]}")
        for shot in self.timeline.shots:
            if shot.shot_id in pending_ids:
                still = still_dir / f"{shot.shot_id}.png"
                if not still.is_file() or still.stat().st_size <= 0:
                    raise RuntimeError(f"FLUX subprocess did not create the requested still for {shot.shot_id}.")
                shot.asset_path = str(still)
                shot.motion_data = {**shot.motion_data, "needs_gpu_flux": False}
        return report

    def _render_parallax_subprocess(self, shot: Any, seed: Path, destination: Path) -> dict[str, Any]:
        command = [sys.executable, "-m", "apex.kaggle_worker.parallax_3d",
            "--image", str(seed), "--out", str(destination), "--duration", str(shot.duration_sec),
            "--move", shot.scene_prompt.camera_move.value, "--fps", "24",
            "--width", str(self.timeline.visual_bible.width), "--height", str(self.timeline.visual_bible.height)]
        if self.cpu_test_mode:
            command.append("--cpu-test-mode")
        code, stdout, stderr = _run_child(command, cwd=self.repo_root, timeout=max(180, int(shot.duration_sec * 90)))
        report = _read_child_json(stdout)
        if code != 0 or not destination.is_file() or destination.stat().st_size <= 0:
            raise RuntimeError(f"Parallax subprocess failed for {shot.shot_id}: {stderr[-1200:]} {stdout[-500:]}")
        return report

    def _render_hero_subprocess(self, shot: Any, seed: Path, destination: Path) -> dict[str, Any]:
        prompt = shot.scene_prompt.compile_i2v_prompt() if shot.scene_prompt else shot.narration_en
        command = [sys.executable, "-m", "apex.kaggle_worker.hero_i2v_wan",
            "--image", str(seed), "--prompt", prompt, "--out", str(destination),
            "--duration", str(shot.duration_sec), "--fps", "24", "--timeout-sec", "780"]
        try:
            code, stdout, stderr = _run_child(command, cwd=self.repo_root, timeout=780)
        except subprocess.TimeoutExpired:
            return {"status": "fallback_required",
                "reason": "Wan2GP child process exceeded the strict 780-second per-clip timeout."}
        except OSError as exc:
            return {"status": "fallback_required",
                "reason": f"Wan2GP child process could not start: {type(exc).__name__}: {exc}"}
        report = _read_child_json(stdout)
        if code == 0 and report.get("status") == "complete" and destination.is_file():
            return report
        return {"status": "fallback_required",
            "reason": report.get("reason") or f"Wan2GP subprocess exit={code}: {stderr[-900:]} {stdout[-500:]}"}

    def _source_for_shot(self, shot: Any, raw_dir: Path) -> tuple[Path, str, bool]:
        destination = raw_dir / f"{shot.shot_id}_raw.mp4"
        if shot.engine in {EngineType.STOCK_SEMANTIC, EngineType.MOTION_3D}:
            source = _resolve_bundle_path(shot.asset_path, self.bundle_dir)
            if source is None:
                raise FileNotFoundError(f"Shot {shot.shot_id} has no packaged verified media asset: {shot.asset_path}")
            shutil.copy2(source, destination)
            return destination, shot.engine.value, False

        if shot.engine == EngineType.REUSABLE_ASSET:
            report = resolve_reusable_cta(
                shot, self.config, self.bundle_dir, self.out_dir, self.work_dir,
                cpu_test_mode=self.cpu_test_mode,
            )
            source = Path(report["path"])
            if not source.is_file() or source.stat().st_size <= 0:
                raise FileNotFoundError(f"Reusable CTA resolver returned no clip for {shot.shot_id}: {source}")
            if report.get("cache_copy"):
                self.work_dir.mkdir(parents=True, exist_ok=True)
                (self.out_dir / "reusable_cache").mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            return destination, str(report.get("engine_used", "reusable_cta")), bool(report.get("fallback_used", False))

        seed = _resolve_bundle_path(shot.asset_path, self.bundle_dir)
        if seed is None:
            candidate = self.work_dir / "stills" / f"{shot.shot_id}.png"
            seed = candidate if candidate.is_file() else None
        if seed is None:
            raise FileNotFoundError(f"Shot {shot.shot_id} requires an approved still seed; none exists for {shot.shot_id}.")
        if shot.engine == EngineType.HERO_I2V:
            report = self._render_hero_subprocess(shot, seed, destination)
            if report.get("status") == "complete":
                return destination, "hero_i2v_wan2gp", False
            fallback = report.get("reason", "Wan2GP failed without diagnostics.")
            parallax = self._render_parallax_subprocess(shot, seed, destination)
            return destination, str(parallax.get("engine", "parallax_25d")), True
        if shot.engine == EngineType.PARALLAX_25D:
            report = self._render_parallax_subprocess(shot, seed, destination)
            return destination, str(report.get("engine", "parallax_25d")), bool(report.get("fallback_reason"))
        raise ValueError(f"Unsupported shot engine in Kaggle worker: {shot.engine}")

    def run(self, *, fix_shot: Optional[str] = None) -> dict[str, Any]:
        shot_ids = [shot.shot_id for shot in self.timeline.shots]
        if fix_shot:
            if fix_shot not in shot_ids:
                raise ValueError(f"--fix-shot {fix_shot} does not exist in this timeline.")
            self.checkpoints.invalidate_shot(fix_shot)

        input_hashes = {shot.shot_id: _shot_input_hash(shot, self.bundle_dir) for shot in self.timeline.shots}
        summary_before = self.checkpoints.get_resume_summary(shot_ids, input_hashes)
        pending_flux = {
            shot.shot_id for shot in self.timeline.shots
            if shot.motion_data.get("needs_gpu_flux") is True
            and not self.checkpoints.is_shot_done(shot.shot_id, input_hashes[shot.shot_id])
        }
        # A single isolated still-generation subprocess exits before any depth or I2V model is loaded.
        flux_report = self._run_flux_subprocess(pending_flux) if pending_flux else {}
        raw_dir = self.work_dir / "raw_shots"
        normalized_dir = self.work_dir / "rendered_shots"
        raw_dir.mkdir(parents=True, exist_ok=True)
        normalized_dir.mkdir(parents=True, exist_ok=True)
        render_records: list[dict[str, Any]] = []

        for shot in self.timeline.shots:
            expected_hash = input_hashes[shot.shot_id]
            if self.checkpoints.is_shot_done(shot.shot_id, expected_hash):
                render_records.append({"shot_id": shot.shot_id, "status": "checkpoint_reused",
                    "path": str(normalized_dir / f"{shot.shot_id}.mp4")})
                continue
            raw, engine_used, fallback_used = self._source_for_shot(shot, raw_dir)
            normalized = normalized_dir / f"{shot.shot_id}.mp4"
            self.finisher.normalize_shot_clip(raw, normalized, shot.duration_sec,
                self.timeline.visual_bible, self.lut_path)
            if not normalized.is_file() or normalized.stat().st_size <= 0:
                raise RuntimeError(f"Shot normalization did not produce a non-empty output for {shot.shot_id}.")
            self.checkpoints.mark_shot_done(shot.shot_id, normalized, {
                "engine_used": engine_used, "fallback_used": fallback_used,
                "duration_sec": shot.duration_sec, "input_hash": expected_hash,
            })
            render_records.append({"shot_id": shot.shot_id, "status": "rendered",
                "engine_used": engine_used, "fallback_used": fallback_used, "path": str(normalized)})

        normalized_clips = [normalized_dir / f"{shot.shot_id}.mp4" for shot in self.timeline.shots]
        missing = [str(path) for path in normalized_clips if not path.is_file() or path.stat().st_size <= 0]
        if missing:
            raise RuntimeError("Required rendered shot clips are missing: " + ", ".join(missing))

        masters = self.finisher.assemble_dual_language_masters(
            self.timeline, self.config, normalized_clips, self.bundle_dir, self.out_dir,
            self.bundle_dir / "assets" / "fonts",
        )
        quality_reports: dict[str, Any] = {}
        qc_failures: list[str] = []
        expected_duration = max(shot.end_sec for shot in self.timeline.shots)
        for language in [self.timeline.primary_lang] + [lang for lang in self.timeline.secondary_langs if lang != self.timeline.primary_lang]:
            master_path = masters.get(language)
            if master_path is None:
                qc_failures.append(f"CinemaFinishingEngine did not create a master for language {language}.")
                continue
            report = self.quality_gate.audit_final_master(master_path, expected_duration,
                self.timeline.visual_bible, self.config.audio_mix.target_lufs)
            quality_reports[language] = report
            if not report.get("passed"):
                qc_failures.append(f"MASTER QC FAILED for {language.upper()}: " + "; ".join(report.get("failures", [])))

        combined_qc = {
            "passed": not qc_failures,
            "language_reports": quality_reports,
            "failures": qc_failures,
        }
        qc_path = self.out_dir / "master_qc_report.json"
        qc_tmp = qc_path.with_name(qc_path.name + ".tmp")
        qc_tmp.write_text(json.dumps(combined_qc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        qc_tmp.replace(qc_path)
        manifest = {
            "status": "failed_qc" if qc_failures else "complete",
            "qc_failures": qc_failures, "master_qc_report": str(qc_path),
            "project_id": self.timeline.project_id, "channel_id": self.timeline.channel_id,
            "topic": self.timeline.topic, "cpu_test_mode": self.cpu_test_mode,
            "resume_before_render": summary_before, "renders": render_records, "flux_report": flux_report,
            "masters": {key: str(value) for key, value in masters.items()},
            "quality_reports": quality_reports,
            "reusable_cta_cache": [str(path) for path in (self.out_dir / "reusable_cache").glob("*") if path.is_file()],
        }
        manifest_path = self.out_dir / "render_manifest.json"
        temporary = manifest_path.with_name(manifest_path.name + ".tmp")
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
        temporary.replace(manifest_path)
        if qc_failures:
            raise RuntimeError("MASTER QC FAILED: " + " | ".join(qc_failures))
        return manifest


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Resumable APEX Kaggle cinema rendering worker.")
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--fix-shot")
    parser.add_argument("--cpu-test-mode", action="store_true")
    parser.add_argument("--repo-root", type=Path)
    args = parser.parse_args(argv)
    try:
        result = KaggleCinemaWorker(args.bundle_dir, args.out_dir, cpu_test_mode=args.cpu_test_mode,
            repo_root=args.repo_root).run(fix_shot=args.fix_shot)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "reason": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
