"""Assemble mapped clips and narration into a synchronized MP4."""

import atexit
import json
import math
import os
import shutil
import subprocess
import uuid
from pathlib import Path


def _ascii_safe(value):
    return str(value).encode("ascii", "backslashreplace").decode("ascii")


def _log(message=""):
    print(_ascii_safe(message))


def _fail(message):
    _log(f"[ERROR] {message}")
    raise SystemExit(1)


def _format_size(byte_count):
    if byte_count < 1024 * 1024:
        return f"{byte_count / 1024:.1f} KB"
    return f"{byte_count / (1024 * 1024):.1f} MB"


REPO_ROOT = Path(__file__).resolve().parents[1]
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working"))).expanduser()
VAULT_DIR = Path(os.environ.get("SWC_VAULT_DIR", str(REPO_ROOT / "vault"))).expanduser()
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "").strip()
package_override = os.environ.get("SWC_PACKAGE_DIR", "").strip()

if package_override:
    override_path = Path(package_override).expanduser()
    candidates = [
        override_path / "documentary_package.json"
        if override_path.is_dir()
        else override_path
    ]
elif TOPIC_SLUG:
    candidates = [
        path for path in WORKING.glob(
            f"*{TOPIC_SLUG}*/documentary_package.json"
        )
        if path.is_file()
    ]
else:
    _fail("SWC_TOPIC_SLUG or SWC_PACKAGE_DIR is required.")

if not candidates or not candidates[0].is_file():
    _fail(f"No package found for configured topic {TOPIC_SLUG!r}.")

package_file = max(candidates, key=lambda path: path.stat().st_mtime)
output_dir = package_file.parent
graphics_dir = output_dir / "graphics_output"

_log("=" * 74)
_log("[INFO] UNIVERSAL ASSEMBLY")
_log("=" * 74)
_log(f"[INFO] Package: {output_dir.name}")
_log()

try:
    with package_file.open("r", encoding="utf-8-sig") as stream:
        package = json.load(stream)
    with (output_dir / "clips_mapping.json").open(
        "r", encoding="utf-8-sig"
    ) as stream:
        mapping = json.load(stream)
except (OSError, UnicodeError, json.JSONDecodeError) as exc:
    _fail(f"Could not read package or clips_mapping.json: {exc}")

if not isinstance(package, dict):
    _fail(f"Package must be a JSON object, got {type(package).__name__}.")
if "shotlist" not in package or not isinstance(package["shotlist"], list):
    _fail("Package 'shotlist' must be a list.")
if not isinstance(mapping, dict):
    _fail(f"Mapping must be a JSON object, got {type(mapping).__name__}.")

shotlist = package["shotlist"]
voice_en = output_dir / "voice_en.mp3"


def probe_media(path, require_video=False, require_audio=False, require_mp4=False):
    """Return ffprobe metadata, rejecting empty, corrupt, or mismatched media."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Media file does not exist: {path}")
    if path.stat().st_size <= 0:
        raise ValueError(f"Media file is empty: {path}")

    command = [
        "ffprobe", "-v", "error",
        "-show_entries",
        "format=format_name,duration:"
        "stream=codec_type,width,height,avg_frame_rate,r_frame_rate",
        "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"ffprobe failed for {path}: {exc}") from exc
    if result.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed for {path}: {_ascii_safe(result.stderr[-300:])}"
        )

    try:
        metadata = json.loads(result.stdout)
        if not isinstance(metadata, dict):
            raise ValueError("ffprobe returned a non-object response.")
        media_format = metadata.get("format")
        streams = metadata.get("streams")
        if not isinstance(media_format, dict) or not isinstance(streams, list):
            raise ValueError("ffprobe returned incomplete media metadata.")
        duration = float(media_format.get("duration", 0))
        format_names = set(
            str(media_format.get("format_name", "")).split(",")
        )
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Could not parse media metadata for {path}: {exc}"
        ) from exc

    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Media duration is invalid for {path}: {duration}")
    if require_mp4 and "mp4" not in format_names:
        raise ValueError(f"Media is not a valid MP4 container: {path}")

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
        raise ValueError(f"Media has no valid video stream: {path}")
    if require_audio and not audio_streams:
        raise ValueError(f"Media has no audio stream: {path}")

    return {
        "duration": duration,
        "format_names": format_names,
        "video_streams": video_streams,
        "audio_streams": audio_streams,
    }


def get_duration(path, require_video=False, require_audio=False, require_mp4=False):
    return probe_media(
        path,
        require_video=require_video,
        require_audio=require_audio,
        require_mp4=require_mp4,
    )["duration"]


def resolve_clip_path(raw_path):
    mapped_path = Path(str(raw_path)).expanduser()
    if mapped_path.is_absolute():
        candidates = [
            mapped_path,
            graphics_dir / mapped_path.name,
            VAULT_DIR / "pixabay" / mapped_path.name,
            VAULT_DIR / mapped_path.name,
        ]
    else:
        candidates = [
            output_dir / mapped_path,
            VAULT_DIR / mapped_path,
            VAULT_DIR / "pixabay" / mapped_path,
            graphics_dir / mapped_path.name,
        ]

    seen = set()
    errors = []
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            if not candidate.is_file():
                continue
            probe_media(
                candidate,
                require_video=True,
                require_mp4=True,
            )
            return candidate
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"{candidate}: {exc}")

    detail = errors[-1] if errors else "file was not found"
    raise ValueError(f"Mapped clip is missing or invalid ({raw_path}): {detail}")


def shot_duration(shot):
    raw_duration = shot.get("duration", 6)
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid duration for shot {shot.get('shot_id')!r}: {raw_duration!r}"
        ) from exc
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(
            f"Shot duration must be positive for {shot.get('shot_id')!r}."
        )
    return duration


try:
    voice_dur = get_duration(voice_en, require_audio=True)
except (OSError, RuntimeError, ValueError) as exc:
    _fail(f"Invalid narration audio {voice_en}: {exc}")

_log(f"[INFO] Voice duration: {voice_dur:.1f}s ({voice_dur / 60:.2f} min)")
_log(f"[INFO] Total shots: {len(shotlist)}")
_log(f"[INFO] Mapped clips: {len(mapping)}")
_log()

ordered_shots = []
missing_shots = []
for index, shot in enumerate(shotlist, 1):
    if not isinstance(shot, dict):
        _fail(f"Shot {index} must be a JSON object.")
    shot_id = str(shot.get("shot_id", "")).strip()
    if not shot_id:
        _fail(f"Shot {index} has no shot_id.")
    if shot_id not in mapping:
        missing_shots.append(shot_id)
        continue

    try:
        clip_path = resolve_clip_path(mapping[shot_id])
        original_duration = shot_duration(shot)
    except (OSError, RuntimeError, ValueError) as exc:
        _fail(f"Invalid mapping for shot {shot_id}: {exc}")

    try:
        order = int(shot_id.split("_")[0])
    except (ValueError, IndexError):
        _log(f"[WARN] Invalid shot order for {shot_id!r}; placing it last.")
        order = 999

    ordered_shots.append({
        "shot_id": shot_id,
        "clip_path": clip_path,
        "original_duration": original_duration,
        "order": order,
    })

if missing_shots:
    _log(
        f"[WARN] {len(missing_shots)} shots have no mapped clip; "
        "available clips will be timed across the full narration."
    )
if not ordered_shots:
    _fail("No valid mapped clips are available for assembly.")

total_shot_dur = sum(shot["original_duration"] for shot in ordered_shots)
if not math.isfinite(total_shot_dur) or total_shot_dur <= 0:
    _fail("Mapped shots have no positive total duration.")
stretch = voice_dur / total_shot_dur
for shot in ordered_shots:
    shot["new_duration"] = shot["original_duration"] * stretch

_log(f"[INFO] Original mapped-shot duration: {total_shot_dur:.1f}s")
_log(f"[INFO] Stretch factor: {stretch:.4f}x")
_log(f"[OK] Ordered {len(ordered_shots)} valid clips")
_log()
_log("[INFO] First five mapped shots:")
for shot in ordered_shots[:5]:
    _log(
        f"  {shot['shot_id']}: {shot['original_duration']:.1f}s "
        f"-> {shot['new_duration']:.1f}s"
    )

temp_dir = output_dir / f"temp_assembly_{uuid.uuid4().hex[:8]}"
temp_dir.mkdir(parents=True, exist_ok=False)
atexit.register(lambda path=temp_dir: shutil.rmtree(path, ignore_errors=True))

_log()
_log("=" * 74)
_log("[INFO] NORMALIZING CLIPS")
_log("=" * 74)

normalized_files = []
for index, shot in enumerate(ordered_shots, 1):
    clip_path = shot["clip_path"]
    out_path = temp_dir / f"{index:03d}_{shot['shot_id']}.mp4"
    new_duration = shot["new_duration"]
    _log(
        f"[{index}/{len(ordered_shots)}] {shot['shot_id']} "
        f"-> {new_duration:.1f}s"
    )

    command = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(clip_path),
        "-map", "0:v:0",
        "-t", f"{new_duration:.3f}",
        "-vf",
        "scale=1920:1080:force_original_aspect_ratio=decrease,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24",
        "-an", "-sn", "-dn",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-threads", os.environ.get("SWC_FFMPEG_THREADS", "0"),
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        str(out_path),
    ]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"FFmpeg exited {result.returncode}: "
                f"{_ascii_safe(result.stderr[-300:])}"
            )
        output_info = probe_media(
            out_path,
            require_video=True,
            require_mp4=True,
        )
        video_stream = output_info["video_streams"][0]
        if (
            int(video_stream.get("width", 0)) != 1920
            or int(video_stream.get("height", 0)) != 1080
        ):
            raise ValueError(f"Unexpected output resolution: {out_path}")
        frame_rate_text = (
            video_stream.get("avg_frame_rate")
            or video_stream.get("r_frame_rate")
            or ""
        )
        numerator, denominator = map(int, frame_rate_text.split("/", 1))
        frame_rate = numerator / denominator if denominator else 0
        if abs(frame_rate - 24) > 0.01:
            raise ValueError(
                f"Unexpected output frame rate {frame_rate_text}: {out_path}"
            )
        if abs(output_info["duration"] - new_duration) > 0.1:
            raise ValueError(
                f"Output duration differs from target for {shot['shot_id']}: "
                f"{output_info['duration']:.3f}s vs {new_duration:.3f}s"
            )

        output_size = out_path.stat().st_size
        _log(f"  [OK] {_format_size(output_size)}")
        normalized_files.append(out_path)
    except (
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        TypeError,
        ValueError,
    ) as exc:
        _log(f"  [ERROR] Could not normalize {shot['shot_id']}: {exc}")
        try:
            out_path.unlink(missing_ok=True)
        except OSError as cleanup_error:
            _log(f"  [WARN] Could not remove failed clip {out_path}: {cleanup_error}")

_log()
_log(f"[INFO] Normalized: {len(normalized_files)}/{len(ordered_shots)} clips")
if len(normalized_files) != len(ordered_shots):
    _fail(
        f"Only {len(normalized_files)}/{len(ordered_shots)} clips normalized; "
        "refusing to assemble an incomplete video."
    )

_log()
_log("=" * 74)
_log("[INFO] CONCATENATING NORMALIZED CLIPS (STREAM COPY)")
_log("=" * 74)

concat_file = temp_dir / "concat.txt"
with concat_file.open("w", encoding="utf-8", newline="\n") as stream:
    for normalized_file in normalized_files:
        path_text = str(normalized_file).replace("\\", "/")
        path_text = path_text.replace("'", "'\\''")
        stream.write(f"file '{path_text}'\n")

temp_video = temp_dir / "temp_video.mp4"
concat_command = [
    "ffmpeg", "-y",
    "-f", "concat", "-safe", "0",
    "-i", str(concat_file),
    "-c", "copy",
    str(temp_video),
]
try:
    result = subprocess.run(
        concat_command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=2400,
        check=False,
    )
except (OSError, subprocess.SubprocessError) as exc:
    _fail(f"FFmpeg concat failed: {exc}")
if result.returncode != 0:
    _fail(f"FFmpeg concat failed: {_ascii_safe(result.stderr[-300:])}")
try:
    concat_info = probe_media(
        temp_video,
        require_video=True,
        require_mp4=True,
    )
except (OSError, RuntimeError, ValueError) as exc:
    _fail(f"Concat output is invalid: {exc}")
if abs(concat_info["duration"] - voice_dur) > 5:
    _fail(
        f"Concat duration {concat_info['duration']:.1f}s does not match "
        f"narration {voice_dur:.1f}s."
    )
try:
    concat_size = temp_video.stat().st_size
except OSError as exc:
    _fail(f"Could not read concat output size: {exc}")
_log(f"[OK] Concat: {_format_size(concat_size)}")

_log()
_log("=" * 74)
_log("[INFO] ADDING NARRATION")
_log("=" * 74)

final_video = output_dir / "video_with_voice.mp4"
partial_video = output_dir / "video_with_voice.partial.mp4"
voice_command = [
    "ffmpeg", "-y",
    "-i", str(temp_video),
    "-i", str(voice_en),
    "-c:v", "copy",
    "-c:a", "aac",
    "-b:a", "192k",
    "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
    "-ac", "2",
    "-ar", "48000",
    "-map", "0:v:0",
    "-map", "1:a:0",
    "-shortest",
    "-movflags", "+faststart",
    str(partial_video),
]
try:
    result = subprocess.run(
        voice_command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        check=False,
    )
except (OSError, subprocess.SubprocessError) as exc:
    _fail(f"FFmpeg narration mux failed: {exc}")
if result.returncode != 0:
    _fail(f"FFmpeg narration mux failed: {_ascii_safe(result.stderr[-500:])}")

try:
    final_info = probe_media(
        partial_video,
        require_video=True,
        require_audio=True,
        require_mp4=True,
    )
    video_stream = final_info["video_streams"][0]
    if (
        int(video_stream.get("width", 0)) != 1920
        or int(video_stream.get("height", 0)) != 1080
    ):
        raise ValueError("Narration mux changed the output resolution.")
    frame_rate_text = (
        video_stream.get("avg_frame_rate")
        or video_stream.get("r_frame_rate")
        or ""
    )
    numerator, denominator = map(int, frame_rate_text.split("/", 1))
    frame_rate = numerator / denominator if denominator else 0
    if abs(frame_rate - 24) > 0.01:
        raise ValueError(f"Narration mux changed the frame rate: {frame_rate_text}")
    if abs(final_info["duration"] - voice_dur) > 5:
        raise ValueError(
            f"Final duration {final_info['duration']:.1f}s differs from "
            f"narration {voice_dur:.1f}s by more than 5 seconds."
        )
except (OSError, RuntimeError, TypeError, ValueError) as exc:
    try:
        partial_video.unlink(missing_ok=True)
    except OSError as cleanup_error:
        _log(f"[WARN] Could not remove invalid partial output: {cleanup_error}")
    _fail(f"Final narration video is invalid: {exc}")

partial_video.replace(final_video)
try:
    final_size = final_video.stat().st_size
except OSError as exc:
    _fail(f"Could not read final output size: {exc}")
_log("[OK] Assembly complete.")
_log(f"[INFO] File: {final_video.name}")
_log(f"[INFO] Size: {_format_size(final_size)}")
_log(f"[INFO] Duration: {final_info['duration'] / 60:.2f} min")

_log()
_log("[INFO] Cleaning temporary files.")
try:
    shutil.rmtree(temp_dir)
except OSError as exc:
    _log(f"[WARN] Temporary files retained: {exc}")

_log()
_log("=" * 74)
_log("[INFO] ASSEMBLY COMPLETE")
_log("=" * 74)
_log(f"[INFO] Output: {final_video}")
_log("[INFO] Preview: open the final video in a media player.")
_log("[INFO] Next: Run subtitle burn-in and compliance stages.")
_log()
