"""Build a validated shot-to-file mapping from stock clips and graphics."""

import json
import math
import os
import subprocess
import sys
from pathlib import Path


def _ascii_safe(value):
    return str(value).encode("ascii", "backslashreplace").decode("ascii")


def _log(message=""):
    print(_ascii_safe(message))


REPO_ROOT = Path(__file__).resolve().parents[1]
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working"))).expanduser()
VAULT_DIR = (
    Path(os.environ.get("SWC_VAULT_DIR", str(REPO_ROOT / "vault"))).expanduser()
    / "pixabay"
)

package_override = os.environ.get("SWC_PACKAGE_DIR", "").strip()
if package_override:
    override_path = Path(package_override).expanduser()
    package_file = (
        override_path / "documentary_package.json"
        if override_path.is_dir()
        else override_path
    )
    if not package_file.is_file():
        _log(f"[06-ERROR] Package not found: {package_file}")
        sys.exit(1)
else:
    topic_slug = os.environ.get("SWC_TOPIC_SLUG", "").strip()
    if not topic_slug:
        _log("[06-ERROR] SWC_TOPIC_SLUG or SWC_PACKAGE_DIR is required.")
        sys.exit(1)
    candidates = [
        path for path in WORKING.glob(
            f"*{topic_slug}*/documentary_package.json"
        )
        if path.is_file()
    ]
    if not candidates:
        _log(f"[06-ERROR] Package not found for topic {topic_slug!r}.")
        sys.exit(1)
    package_file = max(candidates, key=lambda path: path.stat().st_mtime)

output_dir = package_file.parent
GRAPHICS_DIR = output_dir / "graphics_output"

_log("=" * 74)
_log("[06] BUILDING CLIP MAPPING")
_log("=" * 74)
_log(f"[INFO] Package: {output_dir.name}")
_log(f"[INFO] Vault: {VAULT_DIR}")
_log(f"[INFO] Graphics: {GRAPHICS_DIR}")
_log()

with package_file.open("r", encoding="utf-8-sig") as stream:
    package = json.load(stream)
if not isinstance(package, dict):
    raise ValueError(f"Package must be a JSON object: {package_file}")
shotlist = package.get("shotlist", [])
if not isinstance(shotlist, list):
    raise ValueError("Package 'shotlist' must be a list.")

_log(f"[INFO] Total shots: {len(shotlist)}")
_log()

all_files = []
if VAULT_DIR.is_dir():
    vault_files = list(VAULT_DIR.rglob("*.mp4"))
    all_files.extend(vault_files)
    _log(f"[INFO] Vault MP4 candidates: {len(vault_files)}")
if GRAPHICS_DIR.is_dir():
    graphics_files = list(GRAPHICS_DIR.glob("*.mp4"))
    all_files.extend(graphics_files)
    _log(f"[INFO] Graphics MP4 candidates: {len(graphics_files)}")

_log(f"[INFO] Total MP4 candidates: {len(all_files)}")
_log()

validation_cache = {}


def _validate_mp4(path):
    """Return whether path is a non-empty, probeable MP4 with video."""
    path = Path(path)
    if path in validation_cache:
        return validation_cache[path]

    try:
        if not path.is_file():
            result = (False, "file is missing")
        elif path.stat().st_size <= 0:
            result = (False, "file is empty")
        else:
            probe = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries",
                    "format=format_name,duration:stream=codec_type,width,height",
                    "-of", "json", str(path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
            if probe.returncode != 0:
                result = (
                    False,
                    f"ffprobe failed: {_ascii_safe(probe.stderr[-240:])}",
                )
            else:
                try:
                    metadata = json.loads(probe.stdout)
                    media_format = metadata.get("format", {})
                    streams = metadata.get("streams", [])
                    duration = float(media_format.get("duration", 0))
                    format_names = set(
                        str(media_format.get("format_name", "")).split(",")
                    )
                    has_video = any(
                        isinstance(stream, dict)
                        and stream.get("codec_type") == "video"
                        and int(stream.get("width", 0)) > 0
                        and int(stream.get("height", 0)) > 0
                        for stream in streams
                    )
                    if (
                        isinstance(metadata, dict)
                        and isinstance(media_format, dict)
                        and isinstance(streams, list)
                        and math.isfinite(duration)
                        and duration > 0
                        and "mp4" in format_names
                        and has_video
                    ):
                        result = (True, "")
                    else:
                        result = (
                            False,
                            "missing MP4 container, video stream, or positive duration",
                        )
                except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
                    result = (False, "ffprobe returned invalid media metadata")
    except (OSError, subprocess.SubprocessError) as exc:
        result = (False, f"media probe failed: {_ascii_safe(exc)}")

    validation_cache[path] = result
    return result


def _rendered_file_candidates(value):
    candidate = Path(str(value)).expanduser()
    if candidate.is_absolute():
        return [candidate]
    return [
        output_dir / candidate,
        GRAPHICS_DIR / candidate,
        VAULT_DIR / candidate,
    ]


rendered_map = {}
invalid_candidates = {}
for shot in shotlist:
    if not isinstance(shot, dict):
        continue
    shot_id = shot.get("shot_id")
    if not isinstance(shot_id, str) or not shot_id.strip():
        continue
    shot_key = shot_id.strip().casefold()
    rendered_file = shot.get("rendered_file")
    if not isinstance(rendered_file, str) or not rendered_file.strip():
        continue
    for candidate in _rendered_file_candidates(rendered_file):
        if candidate.suffix.lower() != ".mp4":
            continue
        is_valid, reason = _validate_mp4(candidate)
        if is_valid:
            rendered_map[shot_key] = candidate
            break
        if candidate.exists():
            invalid_candidates.setdefault(shot_key, []).append(
                f"{candidate.name}: {reason}"
            )

file_map = {}
for path in all_files:
    stem = path.stem.casefold()
    for shot in shotlist:
        if not isinstance(shot, dict):
            continue
        shot_id = shot.get("shot_id")
        if not isinstance(shot_id, str) or not shot_id.strip():
            continue
        shot_key = shot_id.strip().casefold()
        if not stem.startswith(shot_key):
            continue

        is_valid, reason = _validate_mp4(path)
        if not is_valid:
            invalid_candidates.setdefault(shot_key, []).append(
                f"{path.name}: {reason}"
            )
            break

        existing = file_map.get(shot_key)
        try:
            path_size = path.stat().st_size
            existing_size = existing.stat().st_size if existing else -1
        except OSError:
            path_size = -1
            existing_size = -1
        if existing is None or path_size > existing_size:
            file_map[shot_key] = path
        break

mapping = {}
missing = []
for index, shot in enumerate(shotlist, 1):
    if not isinstance(shot, dict):
        missing.append(f"index_{index}")
        continue
    shot_id = shot.get("shot_id")
    if not isinstance(shot_id, str) or not shot_id.strip():
        missing.append(f"index_{index}")
        continue
    shot_id = shot_id.strip()
    shot_key = shot_id.casefold()
    path = rendered_map.get(shot_key) or file_map.get(shot_key)
    if path:
        try:
            mapping[shot_id] = str(path.resolve())
        except OSError:
            mapping[shot_id] = str(path.absolute())
    else:
        missing.append(shot_id)

_log("=" * 74)
_log("[INFO] MAPPING RESULTS")
_log("=" * 74)
_log()
_log(f"[OK] Matched: {len(mapping)}/{len(shotlist)}")
_log(f"[WARN] Missing or invalid: {len(missing)}")

if missing:
    _log()
    _log("[WARN] Unmapped shots:")
    for shot_id in missing[:20]:
        _log(f"  - {shot_id}")
        for reason in invalid_candidates.get(shot_id.casefold(), [])[:3]:
            _log(f"      Invalid media candidate: {reason}")
    if len(missing) > 20:
        _log(f"  ... and {len(missing) - 20} more")

_log()
_log("[INFO] Sample matches:")
for index, (shot_id, path) in enumerate(list(mapping.items())[:10], 1):
    _log(f"  {index}. {shot_id}")
    _log(f"     {Path(path).name}")

_log()
mapping_file = output_dir / "clips_mapping.json"
temporary_mapping = mapping_file.with_name(mapping_file.name + ".tmp")
with temporary_mapping.open("w", encoding="utf-8", newline="\n") as stream:
    json.dump(mapping, stream, indent=2, ensure_ascii=False)
    stream.write("\n")
os.replace(temporary_mapping, mapping_file)
_log(f"[INFO] Saved: {mapping_file.name}")

incomplete_marker = output_dir / ".clips_incomplete.json"
if not missing and incomplete_marker.exists():
    incomplete_marker.unlink()

_log()
_log("=" * 74)
_log("[INFO] MAPPING COMPLETE")
_log("=" * 74)
_log()

if not missing:
    _log("[OK] All shots mapped.")
    _log("[INFO] Ready for assembly: run 07c_assemble_universal.py")
else:
    _log(
        f"[CLIPS-WARN] {len(missing)} shots are unmapped; "
        "graphic fallback may be required."
    )
    with incomplete_marker.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump({"missing": missing}, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    sys.exit(0)

_log()
