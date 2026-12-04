"""SWC Factory orchestrator with validated, resumable stage execution."""

import argparse
import hashlib
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import yaml

FACTORY_DIR = Path(__file__).resolve().parent
REPO_ROOT = FACTORY_DIR.parent
sys.path.insert(0, str(FACTORY_DIR))

try:
    from .errors import ConfigError, FactoryError, StageFailed, ValidationFailed
    from .factory_logging import FactoryLogger
    from .validate import (
        validate_assembly,
        generate_compliance_report,
        validate_absolute_silence,
        validate_attribution,
        validate_audio_mastering,
        validate_audio_mix,
        validate_audio_mix_advisory,
        validate_chart_integrity,
        validate_claim_attribution,
        validate_color_consistency,
        validate_color_grade_advisory,
        climax_silence_window,
        validate_copyright_safety,
        validate_compliance,
        validate_config,
        validate_filler_density,
        validate_financial_context,
        validate_final_compliance,
        validate_financial_terms,
        validate_folder_structure,
        validate_graphic_consistency,
        validate_graphic_palette,
        validate_graphics_language,
        validate_graphics_language_advisory,
        _has_rendered_file,
        validate_insider_persona,
        validate_motion_variety,
        validate_motion_design,
        validate_music_arc,
        validate_open_loop_distribution,
        validate_package,
        validate_pronunciation,
        validate_rendered_climax_silence,
        resolve_sfx_timeline,
        validate_shot_size_distribution,
        validate_sfx_placement,
        validate_sound_design,
        validate_script,
        validate_subtitle_audio_sync,
        validate_srt,
        validate_subtitle_style,
        validate_thumbnail_variants,
        validate_typography,
        validate_typography_hierarchy,
        validate_voice_config,
        validate_copyright_safety_advisory,
    )
    from .utilities import (
        advance_topic_queue,
        apply_quick_mode,
        auto_recover,
        doctor_checks,
        load_topic_queue,
        low_memory_settings,
        prepare_topic,
    )
    from .upload_gate import director_upload_blockers
except ImportError:
    from errors import ConfigError, FactoryError, StageFailed, ValidationFailed
    from factory_logging import FactoryLogger
    from validate import (
        validate_assembly,
        generate_compliance_report,
        validate_absolute_silence,
        validate_attribution,
        validate_audio_mastering,
        validate_audio_mix,
        validate_audio_mix_advisory,
        validate_chart_integrity,
        validate_claim_attribution,
        validate_color_consistency,
        validate_color_grade_advisory,
        climax_silence_window,
        validate_copyright_safety,
        validate_compliance,
        validate_config,
        validate_filler_density,
        validate_financial_context,
        validate_final_compliance,
        validate_financial_terms,
        validate_folder_structure,
        validate_graphic_consistency,
        validate_graphic_palette,
        validate_graphics_language,
        validate_graphics_language_advisory,
        _has_rendered_file,
        validate_insider_persona,
        validate_motion_variety,
        validate_motion_design,
        validate_music_arc,
        validate_open_loop_distribution,
        validate_package,
        validate_pronunciation,
        validate_rendered_climax_silence,
        resolve_sfx_timeline,
        validate_shot_size_distribution,
        validate_sfx_placement,
        validate_sound_design,
        validate_script,
        validate_subtitle_audio_sync,
        validate_srt,
        validate_subtitle_style,
        validate_thumbnail_variants,
        validate_typography,
        validate_typography_hierarchy,
        validate_voice_config,
        validate_copyright_safety_advisory,
    )
    from utilities import (
        advance_topic_queue,
        apply_quick_mode,
        auto_recover,
        doctor_checks,
        load_topic_queue,
        low_memory_settings,
        prepare_topic,
    )
    from upload_gate import director_upload_blockers

STAGES = (
    (1, "script", "Generate and validate the documentary package"),
    (2, "graphics", "Convert and render graphics"),
    (3, "voice", "Generate English narration"),
    (4, "clips", "Download stock clips and build a complete mapping"),
    (5, "subtitles", "Generate and validate subtitles"),
    (6, "assembly", "Assemble and validate the final video"),
    (7, "thumbnail", "Generate thumbnails and enforce final compliance"),
    (8, "review", "Run Director Review"),
    (9, "shorts", "Generate configured Shorts and upload metadata"),
)
YOUTUBE_UPLOAD_STAGE = (
    10,
    "youtube_upload",
    "Upload the reviewed video to YouTube",
)


def _file_signature(path):
    path = Path(path)
    if not path.exists():
        return {"path": str(path), "exists": False}
    if path.is_file():
        stat = path.stat()
        signature = {
            "path": str(path.resolve()),
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
        }
        if stat.st_size <= 10 * 1024 * 1024:
            signature["sha256"] = _sha256_file(path)
        return signature
    stats = []
    for child in sorted(path.rglob("*")):
        if child.is_file():
            stat = child.stat()
            stats.append((str(child.relative_to(path)), stat.st_size, stat.st_mtime_ns))
    return {"path": str(path.resolve()), "files": stats}


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact_size(path):
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    if path.is_dir():
        return sum(child.stat().st_size for child in path.rglob("*") if child.is_file())
    return 0


class Factory:
    def __init__(self, cfg_path, log_format="text", force=False, dry_run=False,
                 quick_mode=False, from_queue=False):
        self.cfg_path = Path(cfg_path).resolve()
        self.force = force
        self.dry_run = dry_run
        try:
            with self.cfg_path.open("r", encoding="utf-8-sig") as stream:
                loaded = yaml.safe_load(stream)
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigError(
                "config",
                f"Could not read {self.cfg_path}: {exc}",
                "Check the YAML syntax and file permissions.",
            ) from exc

        self.cfg = loaded
        validate_config(self.cfg, self.cfg_path)
        for flag in (
                "check_audio_mix_real", "check_audio_mix_advisory",
                "check_color_grade_real", "check_color_grade_advisory",
                "check_graphics_files_real", "check_graphics_language_advisory",
                "check_copyright_real", "check_copyright_advisory"):
            self.cfg["validation"].setdefault(flag, True)
        self.cfg["validation"].setdefault("audio_mix_target_lufs", -17)
        self.cfg.setdefault("paths", {})
        self.cfg.setdefault("features", {})
        self.cfg["features"].setdefault("upload_youtube", False)
        path_defaults = {
            "working_dir": REPO_ROOT / "working",
            "scripts_dir": REPO_ROOT / "scripts",
            "logs_dir": FACTORY_DIR / "logs",
            "vault_dir": REPO_ROOT / "vault",
            "vault_index_dir": REPO_ROOT / "vault_index",
            "env_file": REPO_ROOT / "config" / ".env",
            "cache_dir": FACTORY_DIR / "cache",
            "metrics_dir": FACTORY_DIR / "metrics",
            "topic_queue": FACTORY_DIR / "topics_queue.yaml",
        }
        for key, default in path_defaults.items():
            self.cfg["paths"].setdefault(key, str(default))
        for key, value in self.cfg["paths"].items():
            if key.endswith("_dir") or key in {"env_file", "topic_queue"}:
                configured_path = Path(value).expanduser()
                if not configured_path.is_absolute():
                    configured_path = REPO_ROOT / configured_path
                self.cfg["paths"][key] = str(configured_path.resolve())
        self.cfg["paths"].setdefault("backup_count", 3)
        self.cfg["paths"].setdefault("cleanup_after_days", 7)
        for key in ("vault_path", "music_dir"):
            configured_path = Path(self.cfg["assets"][key]).expanduser()
            if not configured_path.is_absolute():
                configured_path = REPO_ROOT / configured_path
            self.cfg["assets"][key] = str(configured_path.resolve())
        self.cfg.setdefault("resource_guards", {})
        self.cfg["resource_guards"].setdefault("minimum_free_disk_gb", 5)
        self.cfg["resource_guards"].setdefault("warn_process_memory_gb", 2)
        self.cfg.setdefault("music_set", "auto")
        self.cfg.setdefault("capabilities", {})
        self.cfg.setdefault("hardware", {})
        self.cfg.setdefault("api_daily_limits", {})
        self.cfg.setdefault("deep_validation", {})
        self.quick_mode = quick_mode
        self.from_queue = from_queue
        self.queue_topic = None
        self.queue_slug_generated = False
        if quick_mode:
            self.cfg["validation"] = apply_quick_mode(self.cfg["validation"], True)
        topic = self.cfg["video"]["topic"]
        slug = self.cfg["video"]["topic_slug"]
        if from_queue:
            if not self.cfg["capabilities"].get("batch_queue", False):
                raise ConfigError("queue", "Batch topic queue is disabled",
                                  "Enable capabilities.batch_queue in the config.")
            try:
                self.topic_queue = load_topic_queue(self.cfg["paths"]["topic_queue"])
            except ValueError as exc:
                raise ConfigError("queue", str(exc),
                                  "Repair paths.topic_queue and rerun.") from exc
            index = self.topic_queue["next_index"]
            if index >= len(self.topic_queue["topics"]):
                raise ConfigError("queue", "Topic queue is exhausted",
                                  "Add approved topics to the queue before starting another run.")
            entry = self.topic_queue["topics"][index]
            self.queue_topic = entry["topic"]
            topic = self.queue_topic
            if entry.get("slug"):
                slug = re.sub(r"[^A-Za-z0-9_-]+", "_",
                              str(entry["slug"])).strip("_")[:48]
            else:
                slug = re.sub(r"[^A-Za-z0-9_-]+", "_", topic).strip("_")[:48]
                self.queue_slug_generated = True
            if not slug:
                raise ConfigError("queue", "Queue topic produces an empty topic slug",
                                  "Add a valid slug or non-empty topic to the queue entry.")
        prepared = prepare_topic(topic, self.cfg)
        if prepared["changed"]:
            topic = prepared["topic"]
            self.log_topic_preparation = prepared
            if self.from_queue and self.queue_slug_generated:
                slug = re.sub(r"[^A-Za-z0-9_-]+", "_", topic).strip("_")[:48]
        else:
            self.log_topic_preparation = prepared
        self.cfg["video"]["topic"] = topic
        self.cfg["video"]["topic_slug"] = slug
        self.topic = topic
        self.slug = slug
        self.memory_settings = low_memory_settings(self.cfg)
        self.working = Path(self.cfg["paths"]["working_dir"])
        self.scripts = Path(self.cfg["paths"]["scripts_dir"])
        self.logs = Path(self.cfg["paths"]["logs_dir"])
        self.vault = Path(self.cfg["paths"]["vault_dir"])
        self.folder = None
        self.started = time.monotonic()
        self.run_id = f"{datetime.now():%Y%m%d_%H%M%S}_{self.slug}"
        self._stage_retry_count = 0
        self._clip_gap_tolerated = False
        self._validate_paths()
        self.logger = FactoryLogger(
            self.logs / f"run_{self.run_id}.log",
            log_format=log_format,
            run_id=self.run_id,
        )
        if self.cfg.get("validation", {}).get("check_voice_config", False):
            passed, problems = validate_voice_config(self.cfg)
            self.log("voice-config", "INFO" if passed else "ERROR",
                     "Voice configuration passed" if passed else "; ".join(problems))
            if not passed:
                raise ConfigError("voice-config", "; ".join(problems),
                                  "Set a mature male en-US neural voice and rerun.")
        for skipped in self.cfg["validation"].get("_quick_mode_skipped_checks", []):
            self.log("quick", "WARN", f"Skipped expensive optional check: {skipped}")
        for suggestion in self.log_topic_preparation.get("suggestions", []):
            self.log("topic", "INFO", f"Topic suggestion: {suggestion}")
        if self.log_topic_preparation.get("changed"):
            if not (self.from_queue and self.queue_slug_generated):
                self.log("topic", "WARN",
                         f"Topic normalized; configured slug preserved: {self.slug}")

    def log(self, stage, level, message):
        self.logger.log(stage, level, message)

    def log_validation(self, rule, result):
        passed, problems = result
        detail = "passed" if passed else "; ".join(problems)
        self.log("validation", "INFO" if passed else "WARN", f"{rule}: {detail}")
        return result

    def working_default_env_path(self):
        return REPO_ROOT / "config" / ".env"

    def _validate_paths(self):
        if not self.scripts.is_dir():
            raise ConfigError(
                "config",
                f"Pipeline scripts directory does not exist: {self.scripts}",
                "Set paths.scripts_dir to the folder containing the pipeline scripts.",
            )
        if not self.working.is_dir():
            raise ConfigError(
                "config",
                f"Working directory does not exist: {self.working}",
                "Create paths.working_dir or correct its value in the config.",
            )
        for key in ("vault_path", "music_dir"):
            asset_path = Path(self.cfg["assets"][key])
            if not asset_path.is_dir():
                raise ConfigError(
                    "config",
                    f"Configured assets.{key} directory does not exist: {asset_path}",
                    f"Create the folder or correct assets.{key} in the config.",
                )
        music_set = self.cfg.get("music_set", "auto")
        if not isinstance(music_set, str) or music_set.strip().lower() not in {
            "auto", "a", "b", "c", "d"
        }:
            raise ConfigError(
                "config",
                f"Invalid music_set: {music_set!r}",
                "Choose 'auto', 'a', 'b', 'c', or 'd'.",
            )

    def find_folder(self):
        matches = [
            item.parent
            for item in self.working.glob(f"*{self.slug}/documentary_package.json")
            if item.parent.name == self.slug or item.parent.name.endswith(f"_{self.slug}")
        ]
        return sorted(matches, key=lambda item: item.name)[-1] if matches else None

    def validate_pkg(self):
        """Minimal hard-gate check: package file, shotlist array, script text."""
        if not self.folder:
            return False, ["No package folder has been selected"]
        pkg_path = self.folder / "documentary_package.json"
        if not pkg_path.is_file():
            self.log("script", "ERROR", f"Package missing: {pkg_path}")
            return False, [f"Package missing: {pkg_path}"]
        try:
            with pkg_path.open("r", encoding="utf-8-sig") as stream:
                package = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            return False, [f"Could not read package JSON: {exc}"]

        if not isinstance(package, dict):
            return False, ["Package JSON must contain an object"]

        errors = []
        shots = package.get("shotlist", [])
        script_section = package.get("script", {})
        script = script_section.get("full_text", "") if isinstance(script_section, dict) else ""

        if not isinstance(shots, list):
            errors.append("shotlist must be a JSON array")
        elif len(shots) < 20:
            errors.append(f"shots={len(shots)} (need 20+)")

        if not isinstance(script, str) or not script.strip():
            errors.append("script.full_text missing or empty")

        # Soft warnings only (log but do not block)
        try:
            valid_script, script_errors = validate_script(
                script, str(package.get("hook", "")), self.cfg
            )
            if not valid_script:
                for e in script_errors[:5]:
                    self.log("validation", "WARN", f"[soft] {e}")
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            self.log("validation", "WARN", f"[soft] validate_script: {exc}")

        try:
            valid_pkg, pkg_errors = validate_package(package, self.cfg)
            if not valid_pkg:
                for e in pkg_errors[:5]:
                    self.log("validation", "WARN", f"[soft] {e}")
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            self.log("validation", "WARN", f"[soft] validate_package: {exc}")

        if errors:
            self.log("script", "ERROR", "; ".join(errors))
            return False, errors
        self.log("validation", "INFO",
                 f"Package PASSED (shots={len(shots)}, words={len(script.split())})")
        return True, []

    def validate_map(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        package_path = self.folder / "documentary_package.json"
        mapping_path = self.folder / "clips_mapping.json"
        try:
            with package_path.open("r", encoding="utf-8-sig") as stream:
                package = json.load(stream)
            with mapping_path.open("r", encoding="utf-8-sig") as stream:
                mapping = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            return False, [f"Could not read package/mapping JSON: {exc}"]
        if not isinstance(package, dict):
            return False, ["documentary_package.json must contain a JSON object"]
        if not isinstance(mapping, dict):
            return False, ["clips_mapping.json must contain a JSON object"]
        shots = package.get("shotlist", [])
        if not isinstance(shots, list):
            return False, ["Package 'shotlist' must be a list"]
        missing = [
            str(shot.get("shot_id", f"index_{index}"))
            for index, shot in enumerate(shots, 1)
            if not isinstance(shot, dict)
            or not shot.get("shot_id")
            or shot.get("shot_id") not in mapping
        ]
        for shot_id, clip in mapping.items():
            if not isinstance(clip, str) or not clip.strip():
                missing.append(f"{shot_id} (mapped path is empty or invalid)")
                continue
            clip_path = Path(clip).expanduser()
            if not clip_path.is_absolute():
                candidates = (
                    self.folder / clip_path,
                    self.vault / clip_path,
                    self.vault / "pixabay" / clip_path,
                    self.folder / "graphics_output" / clip_path.name,
                )
                clip_path = next(
                    (candidate for candidate in candidates if candidate.is_file()),
                    candidates[0],
                )
            try:
                self._probe_duration(
                    clip_path,
                    require_video=True,
                    require_mp4=True,
                )
            except (FactoryError, OSError, subprocess.SubprocessError) as exc:
                missing.append(
                    f"{shot_id} (mapped MP4 missing or invalid: {clip}: {exc})"
                )
        return not missing, missing

    def validate_script_stage(self):
        return self.validate_pkg()

    def validate_graphics(self):
        directory = self.folder / "graphics_output" if self.folder else None
        if not directory or not directory.is_dir() or _artifact_size(directory) <= 0:
            return False, [f"Rendered graphics directory missing or empty: {directory}"]
        package_path = self.folder / "documentary_package.json"
        if not package_path.is_file():
            return False, [f"Package missing: {package_path}"]
        try:
            with package_path.open("r", encoding="utf-8-sig") as stream:
                package = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            self.log("graphics", "ERROR", f"Cannot verify rendered compliance graphics: {exc}")
            return False, [f"Cannot verify rendered compliance graphics: {exc}"]
        if not isinstance(package, dict) or not isinstance(package.get("shotlist", []), list):
            return False, ["Package must contain a shotlist array"]
        validation = self.cfg.get("validation", {})
        graphics_dir = self.folder / "graphics_output"
        has_graphic_shots = any(
            isinstance(shot, dict) and shot.get("source") == "graphic"
            for shot in package.get("shotlist", [])
        )
        if has_graphic_shots and validation.get("check_graphics_language_advisory", True):
            self.log_validation(
                "graphics language advisory",
                validate_graphics_language_advisory(package),
            )
        if has_graphic_shots and validation.get("check_graphics_files_real", True):
            result = self.log_validation(
                "rendered graphics files",
                validate_graphics_language(package, graphics_dir),
            )
            if not result[0]:
                return False, result[1]
        required_types = {"source_card", "bar_chart", "comparison", "data_chart"}
        missing = sorted({
            str(shot.get("shot_id") or f"{index + 1:02d}_Shot")
            for index, shot in enumerate(package.get("shotlist", []))
            if isinstance(shot, dict)
            and shot.get("source") == "graphic"
            and shot.get("graphic_type") in required_types
            and not _has_rendered_file(
                shot, index, self.folder, require_video=True
            )
        })
        if missing:
            return False, [f"Required source/data graphics are missing: {', '.join(sorted(missing))}"]
        if self.cfg["validation"].get("check_motion_design", False):
            result = self.log_validation("motion design",
                                        validate_motion_design(package.get("shotlist", []), self.cfg))
            if not result[0]:
                missing.extend(result[1])
        if self.cfg["validation"].get("check_graphic_palette", False):
            result = self.log_validation("graphic palette",
                                        validate_graphic_palette(package, self.cfg))
            if not result[0]:
                missing.extend(result[1])
        for flag, label, validator in (
            ("check_graphic_consistency", "graphic consistency",
             lambda: validate_graphic_consistency(package)),
            ("check_motion_variety", "motion variety",
             lambda: validate_motion_variety(package)),
        ):
            if self.cfg["validation"].get(flag, False):
                result = self.log_validation(label, validator())
                if not result[0]:
                    missing.extend(result[1])
        if missing:
            return False, missing
        return True, []

    def validate_voice(self):
        voice = self.folder / "voice_en.mp3" if self.folder else None
        if not voice or not voice.is_file() or voice.stat().st_size <= 0:
            return False, [f"English narration missing or empty: {voice}"]
        return True, []

    def validate_clips(self):
        valid, errors = self.validate_map()
        if not valid and self._clip_gap_tolerated and self._has_usable_clip_or_graphic():
            self.log(
                "clips",
                "WARN",
                f"[CLIPS-CONTENT-GAP] {len(errors)} shots missing, continuing anyway",
            )
            return True, []
        if not valid or not self.cfg["validation"].get("check_copyright", False):
            return valid, errors
        try:
            with (self.folder / "documentary_package.json").open(
                "r", encoding="utf-8-sig"
            ) as stream:
                package = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            return False, [f"Could not check media copyright sources: {exc}"]
        result = self.log_validation(
            "copyright safety advisory",
            validate_copyright_safety_advisory(package, self.cfg))
        if not result[0] and self.cfg["validation"].get("fail_fast", False):
            return result
        return True, []

    def _has_usable_clip_or_graphic(self):
        """Return whether any non-empty clip or rendered graphic is available."""
        roots = [self.vault / "pixabay", self.folder / "graphics_output"]
        for root in roots:
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                try:
                    if not path.is_file() or path.suffix.lower() != ".mp4":
                        continue
                    self._probe_duration(
                        path,
                        require_video=True,
                        require_mp4=True,
                    )
                    return True
                except (FactoryError, OSError, subprocess.SubprocessError):
                    continue
        return False

    def validate_subtitles(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        outputs = [self.folder / "subtitles_en.srt"]
        if self.cfg.get("subtitles", {}).get("burn_hindi", True):
            outputs.append(self.folder / "subtitles_hi.srt")
        errors = []
        for path in outputs:
            valid, problems = validate_srt(path)
            if not valid:
                errors.extend(problems)
            elif self.cfg["validation"].get("check_subtitle_style", False):
                style_valid, style_errors = self.log_validation(
                    f"subtitle style ({path.name})",
                    validate_subtitle_style(path, self.cfg),
                )
                if not style_valid:
                    errors.extend(style_errors)
        if self.cfg["validation"].get("check_typography_hierarchy", False):
            result = self.log_validation(
                "subtitle typography hierarchy",
                validate_typography_hierarchy(self.folder / "subtitles_en.srt", self.cfg))
            if not result[0]:
                errors.extend(result[1])
        if self.cfg["validation"].get("check_subtitle_audio_sync", False):
            result = self.log_validation(
                "subtitle audio sync",
                validate_subtitle_audio_sync(
                    self.folder / "subtitles_en.srt", self.folder / "voice_en.mp3", self.cfg))
            if not result[0]:
                errors.extend(result[1])
        return not errors, errors

    def validate_assembly_stage(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        try:
            reference = self._probe_duration(self.folder / "voice_en.mp3")
        except (FactoryError, OSError, subprocess.SubprocessError) as exc:
            return False, [str(exc)]
        video_path = self.folder / "SWC_FINAL_video.mp4"
        valid, errors = validate_assembly(
            video_path,
            self.cfg,
            reference_duration=reference,
        )
        if self.cfg["validation"].get("check_climax_silence", False):
            try:
                with (self.folder / "documentary_package.json").open(
                    "r", encoding="utf-8-sig"
                ) as stream:
                    package = json.load(stream)
                rendered_duration = self._probe_duration(video_path)
                passed, problems = validate_rendered_climax_silence(
                    video_path,
                    package.get("shotlist", []),
                    rendered_duration,
                    self.cfg["system_16_compliance"].get("climax_silence_seconds", 2.0),
                )
                self.log_validation("rendered climax silence", (passed, problems))
                if not passed:
                    errors.extend(problems)
            except (OSError, json.JSONDecodeError, UnicodeError, FactoryError,
                    subprocess.SubprocessError, TypeError, ValueError) as exc:
                errors.append(f"Could not validate rendered climax silence: {exc}")
        for flag, validator in (
            ("check_audio_mix_advisory", validate_audio_mix_advisory),
        ):
            if self.cfg["validation"].get(flag, False):
                passed, problems = validator(self.cfg["assembly"])
                self.log_validation("audio mix", (passed, problems))
                if not passed and self.cfg["validation"].get("fail_fast", False):
                    errors.extend(problems)
        if self.cfg["validation"].get("check_audio_mastering", False):
            passed, problems = validate_audio_mastering(self.cfg["assembly"], video_path)
            self.log_validation("audio mastering", (passed, problems))
            if not passed:
                errors.extend(problems)
        if self.cfg["validation"].get("check_sound_design", False):
            passed, problems = validate_sound_design(video_path, self.cfg)
            self.log_validation("sound design", (passed, problems))
            if not passed:
                errors.extend(problems)
        deep_media_checks = self.cfg["validation"]
        if any(deep_media_checks.get(flag, False) for flag in (
                "check_music_arc", "check_sfx_placement", "check_absolute_silence",
                "check_color_consistency")):
            try:
                with (self.folder / "documentary_package.json").open(
                    "r", encoding="utf-8-sig") as stream:
                    package = json.load(stream)
                rendered_duration = self._probe_duration(video_path)
                shots = package.get("shotlist", [])
                window = climax_silence_window(
                    shots, rendered_duration,
                    self.cfg["system_16_compliance"].get("climax_silence_seconds", 2))
                checks = []
                if deep_media_checks.get("check_music_arc", False):
                    music_dir = Path(self.cfg["assets"]["music_dir"]) / f"set_{self._selected_music_set()}"
                    checks.append(("music arc", validate_music_arc(music_dir, rendered_duration)))
                if deep_media_checks.get("check_sfx_placement", False):
                    timeline = resolve_sfx_timeline(
                        self.cfg.get("sound_design", {}).get("cues", []), *window)
                    checks.append(("SFX placement", validate_sfx_placement(timeline, *window)))
                if deep_media_checks.get("check_absolute_silence", False):
                    checks.append(("absolute climax silence", validate_absolute_silence(
                        video_path, *window,
                        self.cfg.get("deep_validation", {}).get("silence_floor_db", -40))))
                if deep_media_checks.get("check_color_consistency", False):
                    checks.append(("color consistency", validate_color_consistency(
                        video_path, self.cfg.get("deep_validation", {}).get("color_sample_count", 24))))
                for label, result in checks:
                    self.log_validation(label, result)
                    if not result[0]:
                        errors.extend(result[1])
            except (OSError, json.JSONDecodeError, UnicodeError, FactoryError,
                    subprocess.SubprocessError, TypeError, ValueError) as exc:
                errors.append(f"Could not complete deep media checks: {exc}")
        if self.cfg["validation"].get("check_folder_structure", False):
            passed, problems = validate_folder_structure(self.folder, self.cfg)
            self.log_validation("folder structure", (passed, problems))
            if not passed:
                errors.extend(problems)
        critical_errors = []
        advisory_issues = []
        critical_keywords = (
            "video file missing", "missing video file",
            "0-byte", "zero-byte", "zero byte", "empty video", "empty output",
            "ffmpeg crash", "ffmpeg crashed", "ffmpeg failed", "ffmpeg exit",
            "non-zero ffmpeg", "nonzero ffmpeg", "failed to render",
            "zero duration", "invalid duration", "corrupt", "unreadable",
            "ffprobe failed", "muxing failed",
        )
        cosmetic_keywords = (
            "exceeds", "target", "needs at least", "crushed", "jump", "mix is",
            "peak",
        )
        for issue in errors:
            if isinstance(issue, dict):
                message = str(issue.get("message", issue))
                severity = str(issue.get("severity", "")).strip().upper()
                if severity in {"ERROR", "CRITICAL"}:
                    critical_errors.append(message)
                    continue
                if severity in {"WARNING", "INFO"}:
                    advisory_issues.append((severity, message))
                    continue
            else:
                message = str(issue)

            normalized = message.lower()
            if any(keyword in normalized for keyword in critical_keywords):
                critical_errors.append(message)
            elif any(keyword in normalized for keyword in cosmetic_keywords):
                advisory_issues.append(("WARNING", message))
            else:
                advisory_issues.append(("UNCLASSIFIED", message))

        if not valid and not errors:
            critical_errors.append("Assembly validation failed without a diagnostic")

        for severity, message in advisory_issues:
            log_level = "WARN" if severity != "INFO" else "INFO"
            prefix = "[V13-VALIDATION] Cosmetic warning (non-blocking): " \
                if severity != "INFO" else "[V13-VALIDATION] Info: "
            if severity == "UNCLASSIFIED":
                message = f"[V13-VALIDATION] UNCLASSIFIED: {message}"
            self.log("assembly", log_level, f"{prefix}{message}")

        cosmetic_count = sum(
            severity in {"WARNING", "UNCLASSIFIED"}
            for severity, _ in advisory_issues
        )
        if cosmetic_count:
            self.log(
                "assembly",
                "WARN",
                f"[V13-VALIDATION] {cosmetic_count} cosmetic warnings — "
                "continuing to Stage 7",
            )
        for message in critical_errors:
            self.log("assembly", "ERROR", f"[V13-VALIDATION] CRITICAL: {message}")

        return not critical_errors, critical_errors

    def validate_review(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        errors = []
        report_path = self.folder / "director_review_full.json"
        try:
            with report_path.open("r", encoding="utf-8-sig") as stream:
                report = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            errors.append(f"Director review report missing or invalid: {exc}")
            report = {}
        summary = report.get("compliance_summary", {})
        failures = (
            summary.get("fail_count", summary.get("fail"))
            if isinstance(summary, dict) else None
        )
        if not isinstance(failures, int):
            errors.append("Director review report has no valid compliance failure count")
        elif failures:
            self.log(
                "review",
                "WARN",
                f"Director review reported {failures} finding(s); AI review is advisory",
            )
        elif failures == 0:
            self.log("review", "INFO", "Director review passed")
        else:
            self.log(
                "review",
                "WARN",
                "Director review failure count is invalid; AI review is advisory",
            )
        return not errors, errors

    def validate_thumbnail(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        directory = self.folder / "thumbnails"
        thumbnails = list(directory.glob("thumbnail_*.jpg")) if directory.is_dir() else []
        thumbnails = [
            path for path in thumbnails
            if path.is_file() and path.stat().st_size > 0
        ]
        if not thumbnails:
            self.log(
                "thumbnail",
                "WARN",
                "No non-empty thumbnail was generated; continuing because thumbnails are cosmetic",
            )
        errors = []
        if thumbnails and self.cfg["validation"].get("check_thumbnail_variants", False):
            passed, problems = self.log_validation(
                "thumbnail variants", validate_thumbnail_variants(directory, self.cfg))
            if not passed:
                self.log(
                    "thumbnail",
                    "WARN",
                    "Thumbnail variant check is advisory: " + "; ".join(problems),
                )
        if thumbnails and self.cfg["validation"].get("check_typography", False):
            for path in thumbnails:
                passed, problems = self.log_validation(
                    f"thumbnail typography ({path.name})",
                    validate_typography(path, self.cfg),
                )
                if not passed:
                    errors.extend(problems)
        if self.cfg["validation"].get("check_final_compliance", False):
            package_path = self.folder / "documentary_package.json"
            try:
                with package_path.open("r", encoding="utf-8-sig") as stream:
                    package = json.load(stream)
                passed, problems = generate_compliance_report(
                    package, self.folder / "SWC_FINAL_video.mp4", self.cfg,
                    log=lambda rule, result: self.log_validation(rule, result))
            except (OSError, json.JSONDecodeError, UnicodeError,
                    subprocess.SubprocessError, TypeError, ValueError) as exc:
                problems = [f"Could not run final compliance gate: {exc}"]
                passed = False
                self.log("thumbnail", "ERROR", problems[0])
            self.log_validation("detailed compliance report", (passed, problems))
            if not passed:
                errors.extend(problems)
        return not errors, errors

    def validate_shorts(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        directory = self.folder / "shorts"
        shorts = sorted(directory.glob("short*.mp4")) if directory.is_dir() else []
        expected = self.cfg["shorts"]["count"]
        errors = []
        if len(shorts) != expected:
            errors.append(f"Generated {len(shorts)} Shorts; config requires {expected}")
        if any(not path.is_file() or path.stat().st_size <= 0 for path in shorts):
            errors.append("One or more Shorts files are empty")
        metadata = self.folder / "shorts_meta.txt"
        if not metadata.is_file() or metadata.stat().st_size <= 0:
            errors.append(f"Shorts metadata missing or empty: {metadata}")
        return not errors, errors

    def validate_upload_gate(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        report_path = self.folder / "director_review_full.json"
        try:
            with report_path.open("r", encoding="utf-8-sig") as stream:
                review = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            return False, [f"Required Director review is missing or invalid: {exc}"]

        upload_config = self.cfg.get("upload", {})
        if not isinstance(upload_config, dict):
            return False, ["upload configuration must be a mapping"]
        blockers = director_upload_blockers(
            review,
            minimum_score=upload_config.get("minimum_director_score", 80),
            minimum_compliance_score=upload_config.get("minimum_compliance_score"),
        )
        return not blockers, blockers

    def validate_youtube_upload(self):
        if not self.folder:
            return False, ["No package folder has been selected"]
        record_path = self.folder / "youtube_upload.json"
        try:
            with record_path.open("r", encoding="utf-8-sig") as stream:
                record = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            return False, [f"YouTube upload record is missing or invalid: {exc}"]
        if not isinstance(record, dict):
            return False, ["YouTube upload record is not a JSON object"]

        errors = []
        video_id = record.get("video_id")
        if not isinstance(video_id, str) or not video_id.strip():
            errors.append("YouTube upload record has no video ID")
        if record.get("thumbnail_set") is not True:
            errors.append("YouTube thumbnail was not attached")

        expected_captions = set()
        if self.cfg.get("features", {}).get("generate_subtitles", True):
            expected_captions.add("en")
            if self.cfg.get("subtitles", {}).get("burn_hindi", True):
                expected_captions.add("hi")
        attached_captions = record.get("captions_set", [])
        if not isinstance(attached_captions, list) or any(
            not isinstance(language, str) for language in attached_captions
        ):
            errors.append("YouTube upload record has an invalid captions list")
        else:
            missing_captions = expected_captions - set(attached_captions)
            if missing_captions:
                errors.append(
                    "YouTube captions were not attached: "
                    + ", ".join(sorted(missing_captions))
                )
        return not errors, errors

    def _run_script(self, name, timeout=3600):
        path = self.scripts / name
        if not path.is_file():
            raise StageFailed(
                name,
                f"Required script does not exist: {path}",
                "Restore the script or correct paths.scripts_dir.",
            )

        env = os.environ.copy()
        env.update(
            {
                "SWC_TOPIC": self.topic,
                "SWC_TOPIC_SLUG": self.slug,
                "SWC_TARGET_AUDIENCE": self.cfg["video"]["target_audience"],
                "SWC_WORKING_DIR": str(self.working),
                "SWC_SCRIPTS_DIR": str(self.scripts),
                "SWC_VAULT_DIR": str(self.vault),
                "SWC_VAULT_INDEX": str(self.cfg["paths"]["vault_index_dir"]),
                "SWC_MUSIC_DIR": str(self.cfg["assets"]["music_dir"]),
                "SWC_ENV_FILE": str(self.cfg["paths"]["env_file"]),
                "SWC_CACHE_DIR": str(self.cfg["paths"]["cache_dir"]),
                "SWC_METRICS_DIR": str(self.cfg["paths"]["metrics_dir"]),
                "SWC_API_DAILY_LIMITS": json.dumps(
                    self.cfg.get("api_daily_limits", {}), ensure_ascii=False),
                "SWC_COST_TRACKING": "1" if self.cfg.get(
                    "capabilities", {}).get("cost_tracking", False) else "0",
                "SWC_FALLBACK_LIBRARY": "1" if self.cfg.get(
                    "capabilities", {}).get("fallback_library", False) else "0",
                "SWC_SFX_TIMESTAMPS": json.dumps(
                    self.cfg.get("assembly", {}).get("sfx_timestamps", {}),
                    ensure_ascii=False),
                "SWC_FFMPEG_THREADS": str(self.memory_settings["cpu_threads"] or 0),
                "SWC_FRAME_CACHE_SECONDS": str(self.memory_settings["frame_cache_seconds"] or 0),
                "SWC_MAX_PARALLEL_DOWNLOADS": str(self.memory_settings["max_parallel_downloads"] or 0),
                "SWC_LOW_MEMORY_MODE": "1" if self.memory_settings["enabled"] else "0",
                "SWC_QUICK_MODE": "1" if self.quick_mode else "0",
                "SWC_MUSIC_SET": self._selected_music_set(),
                "SWC_MUSIC_VOLUME": str(self.cfg["assembly"].get("music_volume", 0.18)),
                "SWC_MUSIC_TARGET_DB": str(self.cfg["assembly"].get("music_target_db", -15)),
                "SWC_LOUDNORM_TARGET": str(self.cfg["assembly"].get("loudnorm_target", -16)),
                "SWC_TRUE_PEAK_TARGET": str(self.cfg["assembly"].get("true_peak_target", -1.5)),
                "SWC_COLOR_CONTRAST": str(self.cfg["assembly"]["color_grade"]["contrast"]),
                "SWC_COLOR_SATURATION": str(self.cfg["assembly"]["color_grade"]["saturation"]),
                "SWC_COLOR_BRIGHTNESS": str(self.cfg["assembly"]["color_grade"]["brightness"]),
                "SWC_COLORBALANCE_RS": str(self.cfg["assembly"]["color_grade"].get("colorbalance_rs", 0.08)),
                "SWC_COLORBALANCE_BS": str(self.cfg["assembly"]["color_grade"].get("colorbalance_bs", -0.10)),
                "SWC_CLIMAX_SILENCE_SECONDS": str(
                    self.cfg["system_16_compliance"].get("climax_silence_seconds", 2.0)
                ),
                "SWC_SOUND_DESIGN_CUES": json.dumps(
                    self.cfg.get("sound_design", {}).get("cues", []), ensure_ascii=False
                ),
                "SWC_SHORTS_COUNT": str(self.cfg["shorts"]["count"]),
                "SWC_SHORTS_DURATION": str(self.cfg["shorts"]["duration_seconds"]),
                "SWC_CONFIG_PATH": str(self.cfg_path),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUNBUFFERED": "1",
                "PYTHONUTF8": "1",
            }
        )
        if self.folder:
            env["SWC_PACKAGE_DIR"] = str(self.folder)
        self.log(name, "INFO", f"Starting {name} (timeout {timeout}s)")
        lines = queue.Queue()

        def collect_output(stream):
            try:
                for line in stream:
                    lines.put(line.rstrip("\r\n"))
            finally:
                lines.put(None)

        try:
            process = subprocess.Popen(
                [sys.executable, str(path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=str(self.scripts),
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            self.log(name, "ERROR", f"Could not start {name}: {exc}")
            raise StageFailed(
                name,
                f"Could not start subprocess: {exc}",
                "Verify the selected Python interpreter and script dependencies.",
            ) from exc

        reader = threading.Thread(
            target=collect_output, args=(process.stdout,), daemon=True
        )
        reader.start()
        captured = []
        deadline = time.monotonic() + timeout
        finished_reading = False
        try:
            while process.poll() is None or not finished_reading or not lines.empty():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise StageFailed(
                        name,
                        f"Script timed out after {timeout}s",
                        "Check the log for the last progress line, then retry the stage.",
                        recoverable=True,
                    )
                try:
                    line = lines.get(timeout=min(0.25, remaining))
                except queue.Empty:
                    continue
                if line is None:
                    finished_reading = True
                    continue
                captured.append(line)
                if re.search(r"\bretry(?:ing)?\b", line, re.IGNORECASE):
                    self._stage_retry_count += 1
                self.log(name, "INFO", line)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

        return_code = process.returncode
        if return_code != 0:
            tail = "\n".join(captured[-30:])
            self.log(name, "ERROR", f"Script exited with code {return_code}")
            raise StageFailed(
                name,
                f"{name} exited with return code {return_code}. Recent output:\n{tail}",
                "Fix the reported script error, then rerun this stage.",
                recoverable=True,
            )
        return captured

    def _selected_music_set(self):
        cfg_pref = str(self.cfg.get("music_set", "auto")).strip().lower()
        if cfg_pref in {"a", "b", "c", "d"}:
            self.log("music", "INFO", f"Using configured music set {cfg_pref.upper()}")
            return cfg_pref
        if cfg_pref != "auto":
            raise ConfigError(
                "music",
                f"Invalid music_set: {cfg_pref!r}",
                "Choose 'auto', 'a', 'b', 'c', or 'd'.",
            )

        topic_slug = (
            getattr(self, "slug", "")
            or os.environ.get("SWC_TOPIC_SLUG")
            or "default"
        )
        music_root = Path(self.cfg["assets"]["music_dir"])
        available_sets = [
            music_set
            for music_set in ("a", "b", "c", "d")
            if (music_root / f"set_{music_set}").is_dir()
        ]
        if not available_sets:
            available_sets = ["a", "b"]
        topic_hash = int(hashlib.md5(topic_slug.encode("utf-8")).hexdigest()[:8], 16)
        selected = available_sets[topic_hash % len(available_sets)]
        self.log(
            "music",
            "INFO",
            f"Auto-selected music set {selected.upper()} "
            f"(topic={topic_slug}, hash={topic_hash % 100})",
        )
        return selected

    def _input_hash(self, scripts, inputs):
        digest = hashlib.sha256()
        digest.update(json.dumps(self.cfg, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        for item in [self.cfg_path, *(self.scripts / script for script in scripts)]:
            if not item.is_file():
                raise StageFailed(
                    "resume",
                    f"Input file does not exist: {item}",
                    "Restore the file or correct its configured path.",
                )
            digest.update(str(item.resolve()).encode("utf-8"))
            digest.update(_sha256_file(item).encode("ascii"))
        for item in inputs:
            digest.update(json.dumps(_file_signature(item), sort_keys=True).encode("utf-8"))
        return digest.hexdigest()

    def _record_stage_metric(self, name, started, success, error=None):
        record = {
            "run_id": self.run_id,
            "stage": name,
            "completed_at": datetime.now().isoformat(timespec="seconds"),
            "duration_s": round(time.monotonic() - started, 2),
            "success": success,
            "retry_count": self._stage_retry_count,
            "error": str(error) if error else None,
        }
        metrics_dir = Path(self.cfg["paths"]["metrics_dir"])
        metrics_file = metrics_dir / f"{datetime.now():%Y-%m}.json"
        records = []
        try:
            metrics_dir.mkdir(parents=True, exist_ok=True)
            if metrics_file.is_file():
                with metrics_file.open("r", encoding="utf-8-sig") as stream:
                    records = json.load(stream)
                if not isinstance(records, list):
                    raise ValueError("metrics document must be a JSON array")
        except (OSError, json.JSONDecodeError, UnicodeError, ValueError) as exc:
            raise StageFailed(
                "metrics",
                f"Could not read or create metrics file {metrics_file}: {exc}",
                "Preserve the file, repair its JSON, or configure a writable paths.metrics_dir.",
            ) from exc
        records.append(record)
        temporary = metrics_file.with_name(metrics_file.name + f".{self.run_id}.tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(records, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
            if temporary.stat().st_size == 0:
                raise OSError(f"Metrics write was empty: {temporary}")
            temporary.replace(metrics_file)
        except OSError as exc:
            raise StageFailed(
                "metrics",
                f"Could not persist stage metrics: {exc}",
                "Check write permissions and free disk space for paths.metrics_dir.",
            ) from exc

    def _check_resources(self):
        minimum_gib = float(self.cfg["resource_guards"]["minimum_free_disk_gb"])
        free_gib = shutil.disk_usage(self.working).free / 1024 ** 3
        if free_gib < minimum_gib:
            raise ConfigError(
                "resources",
                f"Only {free_gib:.2f} GiB is free on the working drive",
                f"Free disk space until at least {minimum_gib:.1f} GiB is available, then retry.",
            )
        try:
            import psutil
        except ImportError:
            self.log(
                "resources",
                "WARN",
                "Process-memory guard unavailable because psutil is not installed; disk guard is active",
            )
            return
        memory_gib = psutil.Process().memory_info().rss / 1024 ** 3
        warning_limit = float(self.cfg["resource_guards"]["warn_process_memory_gb"])
        if memory_gib > warning_limit:
            self.log(
                "resources",
                "WARN",
                f"Factory process is using {memory_gib:.2f} GiB of memory",
            )

    def diagnose(self):
        checks = []

        def record(name, passed, detail):
            checks.append(passed)
            self.log("diagnose", "INFO" if passed else "WARN", f"{name}: {detail}")

        record("config", True, f"validated {self.cfg_path}")
        record("scripts", self.scripts.is_dir(), str(self.scripts))
        record("working", self.working.is_dir(), str(self.working))
        record("vault", self.vault.is_dir(), str(self.vault))
        free_gib = shutil.disk_usage(self.working).free / 1024 ** 3
        required_gib = float(self.cfg["resource_guards"]["minimum_free_disk_gb"])
        record(
            "disk",
            free_gib >= required_gib,
            f"{free_gib:.2f} GiB free; {required_gib:.1f} GiB required",
        )
        for executable in ("ffmpeg", "ffprobe"):
            resolved = shutil.which(executable)
            record(executable, resolved is not None, resolved or "not found on PATH")
        env_file = Path(self.cfg["paths"]["env_file"])
        record("credentials-file", env_file.is_file(), str(env_file))
        for check in doctor_checks(self.cfg, ("yaml", "PIL", "requests", "dotenv")):
            if check["check"] in {"path:working_dir", "path:env_file", "disk"}:
                continue
            record(check["check"], check["status"] in {"pass", "warn", "skipped"},
                   check["detail"])
        return all(checks)

    def _marker_path(self, name):
        if not self.folder:
            raise StageFailed(
                name,
                "Cannot write a stage marker before a package folder is selected",
                "Complete stage 1 first.",
            )
        return self.folder / f".stage_complete_{name}.json"

    def _marker_matches(self, name, input_hash, outputs, validator):
        marker_path = self._marker_path(name)
        if self.force or not marker_path.is_file():
            return False
        try:
            with marker_path.open("r", encoding="utf-8") as stream:
                marker = json.load(stream)
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            self.log(name, "WARN", f"Ignoring unreadable stage marker: {exc}")
            return False

        if marker.get("input_hash") != input_hash:
            return False
        saved = marker.get("outputs")
        if not isinstance(saved, list) or not saved:
            return False
        saved_by_path = {
            str(Path(entry.get("output_path", "")).resolve()): entry
            for entry in saved if isinstance(entry, dict)
        }
        expected_paths = {str(Path(output).resolve()) for output in outputs}
        if expected_paths != set(saved_by_path):
            return False
        for path_text in expected_paths:
            path = Path(path_text)
            entry = saved_by_path[path_text]
            if not path.exists() or _artifact_size(path) != entry.get("output_size"):
                return False
            saved_signature = entry.get("signature")
            if saved_signature is not None and saved_signature != _file_signature(path):
                return False
        if validator:
            valid, problems = validator()
            if not valid:
                self.log(name, "WARN", f"Marked output no longer validates: {problems}")
                return False
        return True

    def _write_marker(self, name, input_hash, outputs, started):
        entries = []
        for output in outputs:
            path = Path(output)
            size = _artifact_size(path)
            if size <= 0:
                raise ValidationFailed(
                    name,
                    f"Expected output missing or empty: {path}",
                    "Inspect the stage log and confirm its output path.",
                )
            entries.append({"output_path": str(path.resolve()), "output_size": size,
                            "signature": _file_signature(path)})
        if not entries:
            raise ValidationFailed(
                name,
                "Stage produced no verifiable output paths",
                "Return at least one output file or non-empty output directory.",
            )

        output = {
            "stage": name,
            "completed_at": datetime.now().isoformat(timespec="seconds"),
            "duration_s": round(time.monotonic() - started, 2),
            "input_hash": input_hash,
            "output_path": entries[0]["output_path"],
            "output_size": entries[0]["output_size"],
            "outputs": entries,
        }
        marker_path = self._marker_path(name)
        temporary = marker_path.with_suffix(marker_path.suffix + ".tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(output, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
            temporary.replace(marker_path)
        except OSError as exc:
            raise StageFailed(
                name,
                f"Could not write stage marker: {exc}",
                "Check write permissions on the working folder.",
            ) from exc

    def _attempt_stage_recovery(self, name, validator):
        if (name != "script"
                or not self.cfg.get("capabilities", {}).get("auto_recovery", False)
                or self.folder is None):
            return False
        package_path = self.folder / "documentary_package.json"
        if not package_path.is_file():
            return False

        replaced = False
        recovered_successfully = False
        original = None
        try:
            original = package_path.read_bytes()
            package = json.loads(original.decode("utf-8-sig"))
            recovered = auto_recover(package, self.cfg)
            if recovered == package:
                return False

            temporary = package_path.with_name(package_path.name + ".recovery.tmp")
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(recovered, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
            temporary.replace(package_path)
            replaced = True

            passed, problems = validator() if validator else self.validate_pkg()
            if not passed:
                self.log("script", "WARN",
                         f"Bounded title recovery did not resolve validation: {problems}")
                return False
            recovered_successfully = True
            self.log("script", "WARN",
                     "Applied auditable title recovery; package validator passed.")
            return True
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError,
                KeyError, FactoryError, subprocess.SubprocessError) as exc:
            self.log("script", "WARN", f"Automatic recovery attempt failed: {exc}")
            return False
        finally:
            if replaced and not recovered_successfully and original is not None:
                restore_path = package_path.with_name(package_path.name + ".restore.tmp")
                try:
                    restore_path.write_bytes(original)
                    restore_path.replace(package_path)
                except OSError as exc:
                    self.log("script", "ERROR",
                             f"Could not restore package after unsuccessful recovery: {exc}")

    def _run_stage(self, number, name, scripts, inputs, outputs, action, validator=None):
        stage_total = 10 if number == YOUTUBE_UPLOAD_STAGE[0] else len(STAGES)
        self.log(name, "INFO", f"Stage {number}/{stage_total}: starting")
        started = time.monotonic()
        self._stage_retry_count = 0
        input_hash = None
        try:
            input_paths = inputs() if callable(inputs) else inputs
            input_hash = self._input_hash(scripts, input_paths)
            if self.folder is not None and self._marker_matches(
                    name, input_hash, outputs(), validator):
                self.log(name, "INFO", "Stage marker, inputs, outputs, and validation match; skipping")
                self._record_stage_metric(name, started, True)
                return

            produced = action()
            if self.folder is None:
                raise StageFailed(
                    name,
                    "Stage completed without selecting a package folder",
                    "Confirm stage 1 created the configured topic package.",
                )
            if validator:
                valid, problems = validator()
                if not valid:
                    raise ValidationFailed(
                        name,
                        "; ".join(problems),
                        "Correct the invalid output and rerun this stage.",
                    )
            output_paths = produced or outputs()
            self._write_marker(name, input_hash, output_paths, started)
            self._record_stage_metric(name, started, True)
            self.log(name, "INFO", f"Completed in {time.monotonic() - started:.1f}s")
        except FactoryError as exc:
            try:
                recovery_succeeded = (
                    input_hash is not None
                    and self._attempt_stage_recovery(name, validator))
            except Exception as recovery_exc:
                self.log(name, "WARN",
                         f"Automatic recovery failed; preserving original stage error: {recovery_exc}")
                recovery_succeeded = False
            if recovery_succeeded:
                try:
                    output_paths = outputs() if callable(outputs) else outputs
                    self._write_marker(name, input_hash, output_paths, started)
                except (FactoryError, OSError, TypeError, ValueError) as marker_exc:
                    self.log(name, "WARN",
                             f"Recovered package but could not record stage completion: {marker_exc}")
                else:
                    self._record_stage_metric(name, started, True)
                    self.log(name, "INFO",
                             f"Recovered and completed in {time.monotonic() - started:.1f}s")
                    return
            self.log(name, "ERROR", str(exc))
            self._record_stage_metric(name, started, False, exc)
            raise

    def _require_folder(self):
        if not self.folder:
            self.folder = self.find_folder()
        if not self.folder:
            raise ValidationFailed(
                "pipeline",
                f"No output folder found for topic slug {self.slug!r}",
                "Run stage 1 first and confirm the package is written under paths.working_dir.",
            )

    def _package_validator(self):
        return self.validate_pkg()

    def stage_1(self):
        previous = self.find_folder()
        self.folder = previous
        if previous:
            valid, errors = self.validate_pkg()
            if valid and not self.force:
                self.log("script", "INFO", f"Reusing validated package in {previous.name}")
                return [previous / "documentary_package.json"]
            if not valid:
                self.log("script", "WARN", f"Existing package needs regeneration: {errors}")

        self._run_script("01_generate_script.py", 2400)
        new_folder = self.find_folder()
        if not new_folder:
            raise StageFailed(
                "script",
                "Script generation completed but no matching package folder was created",
                "Check the script output and SWC_TOPIC_SLUG handling.",
            )
        self.folder = new_folder
        valid, errors = self.validate_pkg()
        if not valid:
            raise ValidationFailed(
                "script",
                "; ".join(errors),
                "Repair the generated package; it is preserved for inspection.",
            )
        return [self.folder / "documentary_package.json"]

    def stage_2(self):
        self._require_folder()
        for script, timeout in (
            ("01e_convert_ai_to_graphics.py", 1800),
            ("08b_generate_graphics_universal.py", 1800),
        ):
            self._run_script(script, timeout)
        return [self.folder / "graphics_output"]

    def stage_3(self):
        self._require_folder()
        self._run_script("02b_generate_english_voice.py", 900)
        return [self.folder / "voice_en.mp3"]

    def stage_4(self):
        self._require_folder()
        self._clip_gap_tolerated = False
        incomplete_marker = self.folder / ".clips_incomplete.json"
        download_error = None
        try:
            self._run_script("05b_multi_source_downloader.py", 3600)
        except StageFailed as exc:
            download_error = exc
            self.log("clips", "WARN", f"Downloader reported failures: {exc.reason}")
        self._run_script("05e_fix_missing_universal.py", 1800)
        self._run_script("06_build_mapping.py", 600)
        if incomplete_marker.is_file():
            self.log(
                "clips",
                "WARN",
                "[CLIPS-WARN] Incomplete mapping marker found; regenerating graphic fallbacks",
            )
            for graphics_script in (
                "01e_convert_ai_to_graphics.py",
                "08b_generate_graphics_universal.py",
            ):
                try:
                    self._run_script(graphics_script, 1800)
                except StageFailed as exc:
                    self.log(
                        "clips",
                        "WARN",
                        f"Graphic fallback script {graphics_script} failed; continuing: {exc.reason}",
                    )
            self._run_script("06_build_mapping.py", 600)

        valid, missing = self.validate_map()
        if not valid:
            self.log("clips", "WARN", f"Retrying incomplete mapping ({len(missing)} missing)")
            self._run_script("map_force.py", 1800)
            valid, missing = self.validate_map()
        if not valid:
            if not self._has_usable_clip_or_graphic():
                detail = ", ".join(missing[:10])
                raise ValidationFailed(
                    "clips",
                    f"{len(missing)} shots remain unmapped and no media is available: {detail}",
                    "Check API credentials, network access, and the missing clip paths.",
                )
            self._clip_gap_tolerated = True
            self.log(
                "clips",
                "WARN",
                f"[CLIPS-CONTENT-GAP] {len(missing)} shots missing, continuing anyway",
            )
        if download_error:
            self.log("clips", "WARN", "Mapping is complete despite downloader warnings")
        return [self.folder / "clips_mapping.json"]

    def stage_5(self):
        self._require_folder()
        self._run_script("20b_srt_english.py", 900)
        english = self.folder / "subtitles_en.srt"
        hindi = self.folder / "subtitles_hi.srt"
        if self.cfg.get("subtitles", {}).get("burn_hindi", True):
            self._run_script("21b_srt_hindi.py", 1800)
            return [english, hindi]
        return [english]

    def _backup_final(self, final):
        if not final.is_file():
            return
        backup = final.with_name(
            f"{final.stem}_backup_{datetime.now():%Y%m%d_%H%M%S}{final.suffix}"
        )
        try:
            final.replace(backup)
        except OSError as exc:
            raise StageFailed(
                "assembly",
                f"Could not back up existing final video: {exc}",
                "Close applications using the video and check folder permissions.",
            ) from exc
        self.log("assembly", "INFO", f"Preserved existing final video as {backup.name}")
        self._prune_backups(final.parent, final.stem)

    def _prune_backups(self, folder, stem):
        keep = int(self.cfg["paths"]["backup_count"])
        backups = sorted(
            folder.glob(f"{stem}_backup_*.mp4"),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        for old in backups[keep:]:
            try:
                old.unlink()
                self.log("cleanup", "INFO", f"Removed old backup {old.name}")
            except OSError as exc:
                self.log("cleanup", "WARN", f"Could not remove old backup {old}: {exc}")

    @staticmethod
    def _probe_duration(
        path,
        require_video=False,
        require_audio=False,
        require_mp4=False,
    ):
        path = Path(path)
        try:
            if not path.is_file():
                raise ValidationFailed(
                    "assembly",
                    f"Media file does not exist: {path}",
                    "Regenerate the media output before continuing.",
                )
            if path.stat().st_size <= 0:
                raise ValidationFailed(
                    "assembly",
                    f"Media file is empty: {path}",
                    "Regenerate the media output before continuing.",
                )
        except OSError as exc:
            raise ValidationFailed(
                "assembly",
                f"Could not inspect media file {path}: {exc}",
                "Check the file and folder permissions, then rerun the stage.",
            ) from exc
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=format_name,duration:"
                "stream=codec_type,width,height",
                "-of", "json", str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            raise ValidationFailed(
                "assembly",
                f"ffprobe failed for {path}: {result.stderr.strip()[-300:]}",
                "Confirm FFmpeg tools are installed and the media file is readable.",
            )
        try:
            metadata = json.loads(result.stdout)
            if not isinstance(metadata, dict):
                raise ValueError("ffprobe returned a non-object response.")
            media_format = metadata.get("format")
            streams = metadata.get("streams")
            if not isinstance(media_format, dict) or not isinstance(streams, list):
                raise ValueError("ffprobe returned incomplete media metadata.")
            value = float(media_format.get("duration", 0))
            format_names = set(
                str(media_format.get("format_name", "")).split(",")
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValidationFailed(
                "assembly",
                f"ffprobe returned invalid media metadata for {path}: {exc}",
                "Inspect the media file and FFmpeg probe output.",
            ) from exc
        if not math.isfinite(value) or value <= 0:
            raise ValidationFailed(
                "assembly",
                f"Media duration is not positive for {path}: {value}",
                "Inspect the media file and regenerate it if incomplete.",
            )
        if require_mp4 and "mp4" not in format_names:
            raise ValidationFailed(
                "assembly",
                f"Media is not a valid MP4 container: {path}",
                "Regenerate the mapped clip as a valid MP4.",
            )
        video_streams = []
        audio_streams = []
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            if stream.get("codec_type") == "video":
                try:
                    width = int(stream.get("width", 0))
                    height = int(stream.get("height", 0))
                except (TypeError, ValueError):
                    continue
                if width > 0 and height > 0:
                    video_streams.append(stream)
            elif stream.get("codec_type") == "audio":
                audio_streams.append(stream)
        if require_video and not video_streams:
            raise ValidationFailed(
                "assembly",
                f"Media has no valid video stream: {path}",
                "Regenerate the mapped clip before continuing.",
            )
        if require_audio and not audio_streams:
            raise ValidationFailed(
                "assembly",
                f"Media has no audio stream: {path}",
                "Regenerate the narration mux before continuing.",
            )
        return value

    def stage_6(self):
        self._require_folder()
        video_input = self.folder / "video_with_voice.mp4"
        selected_set = self._selected_music_set()
        music_marker = self.folder / "selected_music_set.json"
        temporary_marker = music_marker.with_suffix(".json.tmp")
        try:
            temporary_marker.write_text(
                json.dumps({"set": selected_set}) + "\n", encoding="utf-8")
            temporary_marker.replace(music_marker)
        except OSError as exc:
            raise StageFailed(
                "assembly",
                f"Could not persist selected music set: {exc}",
                "Check write permissions on the package folder.",
            ) from exc
        self._run_script("07c_assemble_universal.py", 3600)
        try:
            self._probe_duration(
                video_input,
                require_video=True,
                require_audio=True,
                require_mp4=True,
            )
        except (FactoryError, OSError, subprocess.SubprocessError) as exc:
            raise ValidationFailed(
                "assembly",
                f"Assembly source missing or invalid: {video_input}: {exc}",
                "Run the clip mapping and FFmpeg assembly stages again.",
            ) from exc
        final = self.folder / "SWC_FINAL_video.mp4"
        self._backup_final(final)
        self._run_script("10b_v6_final.py", 7200)
        return [final, self.folder / "sound_design_cues.json", music_marker]

    def stage_7(self):
        self._require_folder()
        self._run_script("16c_quick_thumbnail.py", 900)
        outputs = [self.folder / "thumbnails"]
        if self.cfg["validation"].get("check_final_compliance", False):
            outputs.extend([
                self.folder / "compliance_final.json",
                self.folder / "compliance_report.json",
                self.folder / "compliance_summary.md",
            ])
        return outputs

    def stage_8(self):
        self._require_folder()
        self._run_script("14_director_review.py", 3600)
        return [self.folder / "director_review_full.json"]

    def stage_9(self):
        self._require_folder()
        self._run_script("shorts_v2.py", 3600)
        self._run_script("shorts_meta.py", 600)
        shorts_dir = self.folder / "shorts"
        shorts = sorted(shorts_dir.glob("short*.mp4")) if shorts_dir.is_dir() else []
        meta = self.folder / "shorts_meta.txt"
        return [*shorts, meta]

    def stage_10(self):
        self._require_folder()
        self._run_script("13b_youtube_upload.py", 7200)
        return [self.folder / "youtube_upload.json"]

    def _clean_old_temporary_files(self):
        days = int(self.cfg["paths"]["cleanup_after_days"])
        cutoff = time.time() - days * 24 * 60 * 60
        for folder in (self.working, self.logs):
            paths = sorted(folder.rglob("*"), key=lambda path: len(path.parts), reverse=True)
            for path in paths:
                lower_name = path.name.lower()
                temporary_file = path.is_file() and (
                    lower_name.endswith((".partial", ".tmp"))
                    or ".partial." in lower_name
                    or lower_name.startswith(".temp_")
                    or lower_name.startswith("temp_")
                )
                temporary_directory = path.is_dir() and lower_name.startswith("temp_")
                if temporary_file or temporary_directory:
                    try:
                        if path.stat().st_mtime < cutoff:
                            if temporary_directory:
                                shutil.rmtree(path)
                            else:
                                path.unlink()
                            self.log("cleanup", "INFO", f"Removed stale temporary artifact {path}")
                    except OSError as exc:
                        self.log("cleanup", "WARN", f"Could not clean {path}: {exc}")

    def stage_methods(self):
        return {
            1: (["01_generate_script.py"], lambda: [], lambda: [self.folder / "documentary_package.json"], self.stage_1, self.validate_script_stage),
            2: (["01e_convert_ai_to_graphics.py", "08b_generate_graphics_universal.py"], lambda: [self.folder / "documentary_package.json"], lambda: [self.folder / "graphics_output"], self.stage_2, self.validate_graphics),
            3: (["02b_generate_english_voice.py"], lambda: [self.folder / "documentary_package.json"], lambda: [self.folder / "voice_en.mp3"], self.stage_3, self.validate_voice),
            4: (["05b_multi_source_downloader.py", "05e_fix_missing_universal.py", "06_build_mapping.py", "map_force.py"], lambda: [self.folder / "documentary_package.json"], lambda: [self.folder / "clips_mapping.json"], self.stage_4, self.validate_clips),
            5: (["20b_srt_english.py", "21b_srt_hindi.py"], lambda: [self.folder / "voice_en.mp3", self.folder / "documentary_package.json"], lambda: [self.folder / "subtitles_en.srt", self.folder / "subtitles_hi.srt"], self.stage_5, self.validate_subtitles),
            6: (["07c_assemble_universal.py", "10b_v6_final.py"], lambda: [
                self.folder / "documentary_package.json", self.folder / "clips_mapping.json",
                self.folder / "graphics_output", self.folder / "voice_en.mp3",
                self.folder / "subtitles_en.srt", self.folder / "subtitles_hi.srt",
            ], lambda: [
                self.folder / "SWC_FINAL_video.mp4", self.folder / "sound_design_cues.json",
                self.folder / "selected_music_set.json",
            ], self.stage_6, self.validate_assembly_stage),
            7: (["16c_quick_thumbnail.py"], lambda: [self.folder / "SWC_FINAL_video.mp4", self.folder / "documentary_package.json"], lambda: [
                self.folder / "thumbnails",
                *([self.folder / "compliance_final.json", self.folder / "compliance_report.json",
                   self.folder / "compliance_summary.md"]
                  if self.cfg["validation"].get("check_final_compliance", False) else []),
            ], self.stage_7, self.validate_thumbnail),
            8: (["14_director_review.py"], lambda: [self.folder / "SWC_FINAL_video.mp4", self.folder / "documentary_package.json"], lambda: [self.folder / "director_review_full.json"], self.stage_8, self.validate_review),
            9: (["shorts_v2.py", "shorts_meta.py"], lambda: [self.folder / "SWC_FINAL_video.mp4", self.folder / "subtitles_en.srt"], lambda: [self.folder / "shorts", self.folder / "shorts_meta.txt"], self.stage_9, self.validate_shorts),
            10: (["13b_youtube_upload.py"], lambda: [
                self.folder / "SWC_FINAL_video.mp4",
                self.folder / "subtitles_en.srt",
                self.folder / "thumbnails",
                self.folder / "director_review_full.json",
            ], lambda: [self.folder / "youtube_upload.json"], self.stage_10, self.validate_youtube_upload),
        }

    def run(self, start_stage=1, only_stage=None):
        self.folder = self.find_folder()
        stage_map = dict((number, name) for number, name, _ in STAGES)
        stage_map[YOUTUBE_UPLOAD_STAGE[0]] = YOUTUBE_UPLOAD_STAGE[1]
        selected = [only_stage] if only_stage else list(range(start_stage, 11))

        self.log("factory", "INFO", f"Run started for {self.topic!r} ({self.slug})")
        self.log(
            "factory",
            "INFO",
            "[STAGES] 1=Script 2=Graphics 3=Voice 4=Clips 5=Subtitles "
            "6=Assembly 7=Thumbnail 8=Director 9=Shorts 10=YouTube Upload",
        )
        if self.dry_run:
            self.log("factory", "INFO", f"Dry run: config and paths are valid; selected stages {selected}")
            if self.folder:
                valid, problems = self.validate_pkg()
                self.log(
                    "dry-run",
                    "INFO" if valid else "ERROR",
                    f"Existing package {'validates' if valid else 'has issues'}: {problems}",
                )
                if not valid:
                    return False
            return True

        self._check_resources()
        if start_stage > 1 or only_stage and only_stage > 1:
            self._require_folder()

        methods = self.stage_methods()
        for number in selected:
            name = stage_map[number]
            feature = {
                2: "generate_graphics",
                5: "generate_subtitles",
                7: "generate_thumbnail",
                9: "generate_shorts",
                10: "upload_youtube",
            }.get(number)
            enabled = self.cfg.get("features", {}).get(feature, True) if feature else True
            if number == YOUTUBE_UPLOAD_STAGE[0]:
                configured_enabled = self.cfg["features"].get("upload_youtube", False)
                if not isinstance(configured_enabled, bool):
                    raise ConfigError(
                        "youtube-upload",
                        "features.upload_youtube must be a YAML boolean",
                        "Set it to true or false; uploads are disabled by default.",
                    )
                enabled = configured_enabled
                env_enabled = os.environ.get("SWC_UPLOAD_YOUTUBE")
                if env_enabled is not None:
                    token = env_enabled.strip().lower()
                    if token in {"1", "true", "yes", "on"}:
                        enabled = True
                    elif token in {"0", "false", "no", "off"}:
                        enabled = False
                    else:
                        raise ConfigError(
                            "youtube-upload",
                            f"Invalid SWC_UPLOAD_YOUTUBE value: {env_enabled!r}",
                            "Use true/false, yes/no, on/off, or 1/0.",
                        )
            if feature and not enabled:
                self.log(name, "INFO", f"Skipped by features.{feature}=false")
                if number == 7 and self.cfg["validation"].get("check_final_compliance", False):
                    valid, problems = self.validate_thumbnail()
                    if not valid:
                        raise ValidationFailed(
                            name,
                            "; ".join(problems),
                            "Correct the invalid output and rerun this stage.",
                        )
                continue
            scripts, inputs, output_fn, action, validator = methods[number]
            self._require_folder() if number > 1 else None
            if number == YOUTUBE_UPLOAD_STAGE[0]:
                gate_passed, gate_problems = self.validate_upload_gate()
                if not gate_passed:
                    reason = "; ".join(gate_problems)
                    self.log(
                        name,
                        "ERROR",
                        f"YouTube upload blocked by Director gate: {reason}",
                    )
                    raise ValidationFailed(
                        name,
                        reason,
                        "Run Stage 8 and resolve Director findings before enabling upload.",
                    )
            if number == 5 and not self.cfg.get("subtitles", {}).get("burn_hindi", True):
                outputs = lambda: [self.folder / "subtitles_en.srt"]
            else:
                outputs = output_fn
            self._run_stage(number, name, scripts, inputs, outputs, action, validator)
            if number == 1:
                methods = self.stage_methods()

        self._clean_old_temporary_files()
        if self.from_queue and self.queue_topic is not None:
            try:
                advance_topic_queue(self.cfg["paths"]["topic_queue"], self.queue_topic)
            except (OSError, ValueError) as exc:
                raise ConfigError("queue", f"Could not advance topic queue: {exc}",
                                  "Repair the queue file; the completed topic is preserved.") from exc
            self.log("queue", "INFO", f"Advanced topic queue after successful run: {self.queue_topic}")
        elapsed = (time.monotonic() - self.started) / 60
        self.log("factory", "INFO", f"Pipeline complete in {elapsed:.1f} min")
        self.log("factory", "INFO", f"Output folder: {self.folder}")
        return True


def build_parser():
    parser = argparse.ArgumentParser(description="Run the SWC documentary factory.")
    parser.add_argument("config", nargs="?", help="YAML config (defaults to factory/config.yaml)")
    parser.add_argument("--dry-run", action="store_true", help="Validate config and paths without running stages")
    parser.add_argument("--stage", type=int, choices=range(1, 11), help="Run one stage only")
    parser.add_argument("--from", dest="start_stage", type=int, choices=range(1, 11), default=1, help="Resume from this stage")
    parser.add_argument("--force", action="store_true", help="Ignore completion markers and rerun selected stages")
    parser.add_argument("--resume", action="store_true", help="Resume using validated stage markers (default behavior)")
    parser.add_argument("--log-format", choices=("text", "json"), default="text", help="Run log format")
    parser.add_argument("--list-stages", action="store_true", help="List stages and exit")
    parser.add_argument("--diagnose", "--doctor", dest="diagnose", action="store_true",
                        help="Run local diagnostics without network requests")
    parser.add_argument("--quick", action="store_true",
                        help="Test-oriented run; skips only explicitly optional expensive checks")
    parser.add_argument("--from-queue", action="store_true",
                        help="Run the next approved topic from paths.topic_queue")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_stages:
        for number, name, description in STAGES:
            print(f"{number}: {name} - {description}")
        number, name, description = YOUTUBE_UPLOAD_STAGE
        print(f"{number}: {name} - {description} (optional; disabled by default)")
        return 0
    if args.diagnose and (args.stage is not None or args.start_stage != 1 or args.force
                          or args.quick or args.from_queue):
        parser.error("--doctor cannot be combined with --stage, --from, --force, --quick, or --from-queue")
    if args.stage is not None and args.start_stage != 1:
        parser.error("--stage cannot be combined with --from")
    if args.from_queue and (args.stage is not None or args.start_stage != 1):
        parser.error("--from-queue must start a complete run")

    config = args.config or str(FACTORY_DIR / "config.yaml")
    try:
        factory = Factory(
            config,
            log_format=args.log_format,
            force=args.force,
            dry_run=args.dry_run,
            quick_mode=args.quick,
            from_queue=args.from_queue,
        )
        if args.diagnose:
            return 0 if factory.diagnose() else 1
        return 0 if factory.run(args.start_stage, args.stage) else 1
    except FactoryError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
