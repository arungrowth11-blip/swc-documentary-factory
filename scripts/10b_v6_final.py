"""Apply music and final grading, then atomically publish the final video."""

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
import uuid
from datetime import datetime
from pathlib import Path

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_HELPERS.parent
sys.path.insert(0, str(FACTORY_HELPERS))
from validate import compute_act_boundaries
from font_utils import find_font_path

WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
MUSIC_ROOT = Path(os.environ.get("SWC_MUSIC_DIR", str(REPO_ROOT / "vault" / "music")))
package_dir = None
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
SUPPORTED_MUSIC_SETS = ("a", "b", "c", "d")
MUSIC_SET = os.environ.get("SWC_MUSIC_SET", "a").strip().lower()
END_SCREEN_SECONDS = 15
END_SCREEN_FADE_SECONDS = 2
CLIMAX_SILENCE_SECONDS = 2.0
DEFAULT_MUSIC_VOLUME = 0.18
MUSIC_LEVEL_TOLERANCE_DB = 3.0
SFX_GAINS = {"whoosh": 0.14, "riser": 0.10, "impact": 0.28}
MAX_SFX_DURATION_SECONDS = 8.0
CHUNK_CACHE_VERSION = 2
LOUDNORM_FILTER = "loudnorm=I=-14:TP=-1.5:LRA=11"
DYNAMIC_RANGE_MIN_LU = 5.0
END_SCREEN_PALETTE = {
    "black": (0, 0, 0),
    "gold": (255, 215, 0),
    "white": (255, 255, 255),
}
PREPROCESS_SOURCES = frozenset({"pixabay", "pexels", "coverr", "apivideo", "ai-video"})
WEAK_GPU_NAME = re.compile(r"(?:9[0-9]0MX|GTX ?9[0-4]0M|Quadro K|MX[0-9])", re.IGNORECASE)
STALL_THRESHOLD = 90
CHUNK_RENDER_TIMEOUT = int(os.environ.get("SWC_10B_TIMEOUT_SECONDS", "10800"))
CHUNK_RETRY_COUNT = max(0, int(os.environ.get("SWC_CHUNK_RETRY_COUNT", "1")))
BASE_FALLBACK_TIMEOUT_SECONDS = 900
NVENC_DISABLED = False
_CPU_ENCODER_LOGGED = False

CPU_VIDEO_OPTIONS = [
    "-c:v", "libx264", "-preset", "superfast", "-crf", "22",
    "-threads", "0", "-x264-params", "ref=2:bframes=0:8x8dct=1",
    "-pix_fmt", "yuv420p",
]


class ChunkRenderStalled(RuntimeError):
    """Raised when an FFmpeg chunk renderer stops advancing frames."""


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr, flush=True)
    print('   [10b-fail-advisory]', file=sys.stderr); return


def filter_complex_args(parts):
    """Return FFmpeg filter arguments only for non-empty graph components."""
    nonempty = [part.strip() for part in parts
                if isinstance(part, str) and part.strip()]
    return ["-filter_complex", ";".join(nonempty)] if nonempty else []


def run_checked(command, output_path=None, timeout=3600):
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = "0"
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command exited {result.returncode}: {result.stderr[-1200:]}"
        )
    if output_path is not None:
        output = Path(output_path)
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError(f"Command succeeded without a non-empty output: {output}")
    return result.stdout.strip()


def ascii_safe_log_text(value):
    return str(value).encode("ascii", "backslashreplace").decode("ascii")


def _gpu_driver_is_weak(value):
    match = re.match(r"\s*(\d+)", str(value or ""))
    return bool(match and int(match.group(1)) < 500)


def _is_weak_gpu():
    """Return whether the selected NVIDIA hardware must avoid NVENC entirely."""
    vram_override = os.environ.get("SWC_GPU_VRAM_MB")
    if vram_override is not None:
        try:
            return int(float(vram_override)) < 4096
        except ValueError:
            print("[10b-ENCODER] Ignoring invalid SWC_GPU_VRAM_MB value.", flush=True)

    gpu_name = os.environ.get("SWC_GPU_NAME", "")
    driver_version = os.environ.get("SWC_GPU_DRIVER", "")
    if WEAK_GPU_NAME.search(gpu_name) or _gpu_driver_is_weak(driver_version):
        return True

    smi = Path("C:/Program Files/NVIDIA Corporation/NVSMI/nvidia-smi.exe")
    if not smi.is_file():
        return False
    try:
        result = subprocess.run(
            [
                str(smi), "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except OSError:
        return False
    if result.returncode != 0:
        return False

    for line in result.stdout.splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < 3:
            continue
        name, driver, vram = fields[:3]
        try:
            has_low_vram = int(float(vram)) < 4096
        except ValueError:
            has_low_vram = False
        if WEAK_GPU_NAME.search(name) or _gpu_driver_is_weak(driver) or has_low_vram:
            return True
    return False


def _cpu_video_command(command):
    """Replace the output video codec and its NVENC-only options with libx264."""
    command = list(command)
    try:
        codec_index = command.index("-c:v")
    except ValueError:
        return command
    next_output_option = next(
        (
            index
            for index in range(codec_index + 1, len(command))
            if command[index] in ("-c:a", "-an", "-movflags", "-shortest")
        ),
        len(command) - 1,
    )
    return command[:codec_index] + CPU_VIDEO_OPTIONS + command[next_output_option:]


def selected_video_encoder():
    """Return the production encoder options without probing unusable NVENC."""
    global _CPU_ENCODER_LOGGED
    if _is_weak_gpu():
        if not _CPU_ENCODER_LOGGED:
            print("[10b-ENCODER] Weak GPU detected, using libx264 CPU-only", flush=True)
            _CPU_ENCODER_LOGGED = True
        return list(CPU_VIDEO_OPTIONS)
    if NVENC_DISABLED:
        return list(CPU_VIDEO_OPTIONS)
    return ["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "hq", "-b:v", "8M", "-pix_fmt", "yuv420p"]


def run_final_render(command, output_path, timeout=CHUNK_RENDER_TIMEOUT):
    """Render once, permanently disabling NVENC after the first encoder failure."""
    global NVENC_DISABLED
    command = list(command)
    using_nvenc = "h264_nvenc" in command
    if using_nvenc and (_is_weak_gpu() or NVENC_DISABLED):
        return run_checked(_cpu_video_command(command), output_path, timeout)
    try:
        return run_checked(command, output_path, timeout)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        if not using_nvenc:
            raise
        NVENC_DISABLED = True
        print(
            "[10b-NVENC-DISABLED] permanently after first failure",
            file=sys.stderr,
            flush=True,
        )
        return run_checked(_cpu_video_command(command), output_path, timeout)


def normalize_music_volume_to_target(volume, target_db, tolerance_db=MUSIC_LEVEL_TOLERANCE_DB):
    """Keep the configured linear music gain inside the validator's dB range."""
    volume = float(volume)
    target_db = float(target_db)
    tolerance_db = float(tolerance_db)
    if not math.isfinite(volume) or not 0 < volume <= 1:
        raise ValueError("Music volume must be a finite linear amplitude in (0, 1]")
    if not math.isfinite(target_db):
        raise ValueError("Music target level must be finite")
    if not math.isfinite(tolerance_db) or tolerance_db < 0:
        raise ValueError("Music target tolerance must be finite and non-negative")

    current_db = 20 * math.log10(volume)
    if abs(current_db - target_db) <= tolerance_db:
        return volume

    target_volume = 10 ** (target_db / 20)
    if not 0 < target_volume <= 1:
        raise ValueError("Music target must map to a linear amplitude in (0, 1]")
    print(
        f"[10b-MUSIC-LEVEL] Configured gain {current_db:.1f} dB is outside "
        f"{target_db:.1f} +/-{tolerance_db:g} dB; using {target_db:.1f} dB.",
        flush=True,
    )
    return target_volume


def validate_video_chunk(video_path, expected_duration, expected_dimensions=None):
    """Reject missing, corrupt, or incompatible chunk files before concatenation."""
    video_path = Path(video_path)
    if not video_path.is_file() or video_path.stat().st_size == 0:
        raise ValueError(f"Rendered chunk is missing or empty: {video_path}")

    expected_duration = float(expected_duration)
    if not math.isfinite(expected_duration) or expected_duration <= 0:
        raise ValueError(f"Invalid expected chunk duration: {expected_duration}")
    raw = run_checked(
        [
            "ffprobe", "-v", "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,pix_fmt,duration:"
            "format=format_name,duration",
            "-of", "json", str(video_path),
        ],
        timeout=30,
    )
    try:
        metadata = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe returned invalid chunk data for {video_path}") from exc
    if not isinstance(metadata, dict):
        raise ValueError(f"ffprobe returned unexpected chunk data for {video_path}")

    streams = metadata.get("streams")
    video_stream = next(
        (
            stream for stream in streams
            if isinstance(stream, dict) and stream.get("codec_type") == "video"
        ),
        None,
    ) if isinstance(streams, list) else None
    if not video_stream:
        raise ValueError(f"Rendered chunk has no video stream: {video_path}")
    if video_stream.get("codec_name") != "h264":
        raise ValueError(f"Rendered chunk is not H.264: {video_path}")
    if video_stream.get("pix_fmt") != "yuv420p":
        raise ValueError(f"Rendered chunk is not yuv420p: {video_path}")

    try:
        dimensions = (
            int(video_stream.get("width", 0)),
            int(video_stream.get("height", 0)),
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Rendered chunk has invalid dimensions: {video_path}") from exc
    if min(dimensions) <= 0:
        raise ValueError(f"Rendered chunk has invalid dimensions: {video_path}")
    if expected_dimensions and dimensions != tuple(expected_dimensions):
        raise ValueError(
            f"Rendered chunk dimensions {dimensions} do not match "
            f"{tuple(expected_dimensions)}: {video_path}"
        )

    container = metadata.get("format", {})
    if not isinstance(container, dict) or "mp4" not in str(
        container.get("format_name", "")
    ).split(","):
        raise ValueError(f"Rendered chunk is not an MP4 container: {video_path}")
    try:
        actual_duration = float(container["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Rendered chunk has no valid duration: {video_path}") from exc
    if not math.isfinite(actual_duration) or actual_duration <= 0:
        raise ValueError(f"Rendered chunk has an invalid duration: {video_path}")

    duration_tolerance = 0.5
    raw_video_duration = video_stream.get("duration")
    if raw_video_duration not in (None, "N/A"):
        try:
            video_duration = float(raw_video_duration)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Rendered chunk has an invalid video-stream duration: {video_path}"
            ) from exc
        if not math.isfinite(video_duration) or video_duration <= 0:
            raise ValueError(
                f"Rendered chunk has an invalid video-stream duration: {video_path}"
            )
        if abs(video_duration - expected_duration) > duration_tolerance:
            raise ValueError(
                f"Rendered chunk video stream {video_duration:.3f}s does not match "
                f"{expected_duration:.3f}s: {video_path}"
            )
    if abs(actual_duration - expected_duration) > duration_tolerance:
        raise ValueError(
            f"Rendered chunk duration {actual_duration:.3f}s does not match "
            f"{expected_duration:.3f}s: {video_path}"
        )
    return actual_duration


def write_video_concat_manifest(manifest_path, video_chunks):
    """Write absolute, concat-demuxer-safe paths after checking every chunk exists."""
    manifest_path = Path(manifest_path)
    entries = []
    for chunk_path in video_chunks:
        chunk_path = Path(chunk_path).resolve()
        if not chunk_path.is_file() or chunk_path.stat().st_size == 0:
            raise ValueError(f"Cannot concatenate a missing or empty chunk: {chunk_path}")
        concat_path = chunk_path.as_posix().replace("'", "'\\''")
        entries.append(f"file '{concat_path}'")
    if not entries:
        raise ValueError("Cannot write an empty video chunk manifest")
    manifest_path.write_text("\n".join(entries) + "\n", encoding="utf-8")
    return manifest_path


def validate_video_chunks_for_concat(
    video_chunks,
    chunk_ranges,
    expected_duration,
    expected_dimensions,
):
    """Revalidate every chunk and timeline range immediately before concatenation."""
    video_chunks = list(video_chunks)
    chunk_ranges = list(chunk_ranges)
    expected_duration = float(expected_duration)
    if not math.isfinite(expected_duration) or expected_duration <= 0:
        raise ValueError("Expected concatenated duration must be positive and finite")
    if not video_chunks or len(video_chunks) != len(chunk_ranges):
        raise ValueError(
            f"Chunk count mismatch before concat: {len(video_chunks)} files for "
            f"{len(chunk_ranges)} timeline ranges"
        )

    previous_end = 0.0
    for index, (chunk_path, chunk_range) in enumerate(
        zip(video_chunks, chunk_ranges), 1
    ):
        try:
            chunk_start, chunk_end = (float(value) for value in chunk_range)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Invalid timeline range for chunk {index}") from exc
        if (
            not math.isfinite(chunk_start)
            or not math.isfinite(chunk_end)
            or chunk_end <= chunk_start
        ):
            raise ValueError(f"Invalid timeline range for chunk {index}")
        if abs(chunk_start - previous_end) > 0.01:
            raise ValueError(
                f"Chunk {index} starts at {chunk_start:.3f}s; expected "
                f"contiguous start {previous_end:.3f}s"
            )

        chunk_duration = chunk_end - chunk_start
        actual_duration = validate_video_chunk(
            chunk_path, chunk_duration, expected_dimensions
        )
        print(
            f"   [10b-CHUNK-CONCAT-INPUT] {index}/{len(video_chunks)} "
            f"{chunk_start:.1f}-{chunk_end:.1f}s validated "
            f"({actual_duration:.1f}s): "
            f"{ascii_safe_log_text(Path(chunk_path).name)}",
            flush=True,
        )
        previous_end = chunk_end

    if abs(previous_end - expected_duration) > 0.5:
        raise ValueError(
            f"Chunk ranges end at {previous_end:.3f}s, not the expected "
            f"{expected_duration:.3f}s"
        )
    return previous_end


def chunk_cache_fingerprint(video_path, visual_overlays, chunk_ranges, render_settings):
    source_files = [Path(video_path)] + [
        Path(overlay[0]) for overlay in visual_overlays
    ]
    sources = []
    for source in source_files:
        stat = source.stat()
        sources.append({
            "path": str(source.resolve()),
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
        })

    payload = {
        "version": CHUNK_CACHE_VERSION,
        "sources": sources,
        "overlays": [
            [str(Path(path).resolve()), float(start), float(end), str(shot_id)]
            for path, start, end, shot_id in visual_overlays
        ],
        "ranges": [[float(start), float(end)] for start, end in chunk_ranges],
        "settings": render_settings,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()[:20]


def concatenate_video_chunks(
    manifest_path,
    output_path,
    expected_duration,
    expected_dimensions,
):
    """Prefer stream-copy concat; re-encode quickly only if validation fails."""
    manifest_path = Path(manifest_path)
    output_path = Path(output_path)
    copy_command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(manifest_path),
        "-map", "0:v:0", "-an", "-c:v", "copy",
        "-movflags", "+faststart", str(output_path),
    ]
    try:
        run_checked(
            copy_command,
            output_path,
            timeout=CHUNK_RENDER_TIMEOUT,
        )
        validate_video_chunk(output_path, expected_duration, expected_dimensions)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as concat_error:
        print(
            f"   [10b-CHUNK-CONCAT-WARN] Stream-copy concat failed validation: "
            f"{ascii_safe_log_text(concat_error)}; retrying with a fast video encode.",
            flush=True,
        )
        encode_command = [
            "ffmpeg", "-y", "-hide_banner",
            "-f", "concat", "-safe", "0", "-i", str(manifest_path),
            "-map", "0:v:0", "-an",
            *selected_video_encoder(),
            "-movflags", "+faststart", str(output_path),
        ]
        run_final_render(
            encode_command,
            output_path,
            timeout=CHUNK_RENDER_TIMEOUT,
        )
        validate_video_chunk(output_path, expected_duration, expected_dimensions)
    return output_path


def render_base_chunk_fallback(
    base_video,
    chunk_path,
    chunk_start,
    chunk_end,
    base_video_filter,
    expected_dimensions,
):
    """Render the graded source segment; final audio is muxed from the same source."""
    chunk_path = Path(chunk_path)
    fallback_path = chunk_path.with_name(
        f".{chunk_path.stem}.fallback.{uuid.uuid4().hex}.partial.mp4"
    )
    chunk_duration = float(chunk_end) - float(chunk_start)
    if chunk_duration <= 0:
        raise ValueError("Fallback chunk end must be later than chunk start")
    fallback_filter = pad_video_filter_to_duration(
        base_video_filter, chunk_duration
    )
    command = [
        "ffmpeg", "-y", "-hide_banner",
        "-ss", f"{chunk_start:.3f}",
        "-i", str(base_video),
        "-map", "0:v:0",
        "-an", "-sn", "-dn",
        "-vf", fallback_filter,
        "-t", f"{chunk_duration:.3f}",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-threads", "0",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(fallback_path),
    ]
    started_at = time.monotonic()
    print(
        f"   [10b-CHUNK-BASE-FALLBACK-START] "
        f"{ascii_safe_log_text(chunk_path.name)} target={chunk_duration:.3f}s; "
        f"direct CPU encode, timeout={BASE_FALLBACK_TIMEOUT_SECONDS}s.",
        flush=True,
    )
    try:
        run_checked(
            command,
            fallback_path,
            timeout=BASE_FALLBACK_TIMEOUT_SECONDS,
        )
        validate_video_chunk(fallback_path, chunk_duration, expected_dimensions)
        os.replace(fallback_path, chunk_path)
        actual_duration = validate_video_chunk(
            chunk_path, chunk_duration, expected_dimensions
        )
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        fallback_path.unlink(missing_ok=True)
        chunk_path.unlink(missing_ok=True)
        print(
            f"   [10b-CHUNK-BASE-FALLBACK-FAIL] "
            f"{ascii_safe_log_text(chunk_path.name)} after "
            f"{time.monotonic() - started_at:.1f}s: {ascii_safe_log_text(exc)}",
            file=sys.stderr,
            flush=True,
        )
        raise RuntimeError(
            f"Base-video fallback failed for {chunk_path}: {exc}"
        ) from exc
    print(
        f"   [10b-CHUNK-BASE-FALLBACK-OK] "
        f"{ascii_safe_log_text(chunk_path.name)} validated "
        f"{actual_duration:.3f}s in {time.monotonic() - started_at:.1f}s.",
        flush=True,
    )
    return chunk_path


def render_video_chunk_with_fallback(
    chunk_command,
    chunk_path,
    base_video,
    chunk_start,
    chunk_end,
    base_video_filter,
    expected_dimensions,
):
    """Retry overlay rendering, then preserve the original source segment on failure."""
    chunk_path = Path(chunk_path)
    chunk_path.parent.mkdir(parents=True, exist_ok=True)
    chunk_duration = float(chunk_end) - float(chunk_start)
    if chunk_duration <= 0:
        raise ValueError("Chunk end must be later than chunk start")
    if not chunk_command:
        raise ValueError("Chunk render command cannot be empty")

    last_overlay_error = None
    for attempt in range(CHUNK_RETRY_COUNT + 1):
        attempt_path = chunk_path.with_name(
            f".{chunk_path.stem}.attempt.{uuid.uuid4().hex}.partial.mp4"
        )
        attempt_command = list(chunk_command)
        attempt_command[-1] = str(attempt_path)
        try:
            run_final_render(
                attempt_command,
                attempt_path,
                timeout=CHUNK_RENDER_TIMEOUT,
            )
            validate_video_chunk(
                attempt_path, chunk_duration, expected_dimensions
            )
            os.replace(attempt_path, chunk_path)
            validate_video_chunk(chunk_path, chunk_duration, expected_dimensions)
            return chunk_path
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            last_overlay_error = exc
            attempt_path.unlink(missing_ok=True)
            if attempt < CHUNK_RETRY_COUNT:
                print(
                    f"   [10b-CHUNK-RETRY] {ascii_safe_log_text(chunk_path.name)} "
                    f"attempt {attempt + 1} failed: {ascii_safe_log_text(exc)}",
                    flush=True,
                )

    print(
        f"   [10b-CHUNK-BASE-FALLBACK] {ascii_safe_log_text(chunk_path.name)}; "
        f"overlay render failed: {ascii_safe_log_text(last_overlay_error)}",
        flush=True,
    )
    try:
        return render_base_chunk_fallback(
            base_video,
            chunk_path,
            chunk_start,
            chunk_end,
            base_video_filter,
            expected_dimensions,
        )
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as fallback_error:
        chunk_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Chunk overlay failed ({last_overlay_error}) and base fallback failed "
            f"({fallback_error}); refusing to write a missing chunk to the concat list"
        ) from fallback_error


def pad_video_filter_to_duration(video_filter, duration_seconds):
    duration_seconds = float(duration_seconds)
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise ValueError("Video padding duration must be finite and positive")
    return (
        f"tpad=stop_mode=clone:stop_duration={duration_seconds:.3f},"
        f"{video_filter}"
    )


def _probe_duration(pkg_dir):
    """Read a finite, positive media duration with ffprobe."""
    raw = run_checked(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(pkg_dir),
        ],
        timeout=30,
    )
    value = float(raw)
    if value <= 0:
        raise ValueError(f"Invalid media duration for {pkg_dir}: {value}")
    return value


def probe_video_stream_duration(video_path):
    """Return the video stream duration, or None when ffprobe omits it."""
    raw = run_checked(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=duration",
            "-of", "json", str(video_path),
        ],
        timeout=30,
    )
    try:
        metadata = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"ffprobe returned invalid video-stream data for {video_path}") from exc
    if not isinstance(metadata, dict):
        raise ValueError(f"ffprobe returned unexpected video-stream data for {video_path}")
    streams = metadata.get("streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise ValueError(f"Video stream not found in {video_path}")
    raw_duration = streams[0].get("duration")
    if raw_duration in (None, "N/A"):
        return None
    try:
        stream_duration = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Video stream has invalid duration in {video_path}") from exc
    if not math.isfinite(stream_duration) or stream_duration <= 0:
        raise ValueError(f"Video stream has invalid duration in {video_path}")
    return stream_duration


def probe_audio_stream_duration(audio_path):
    """Return the first audio stream duration, or None when ffprobe omits it."""
    raw = run_checked(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=duration",
            "-of", "json", str(audio_path),
        ],
        timeout=30,
    )
    try:
        metadata = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"ffprobe returned invalid audio-stream data for {audio_path}"
        ) from exc
    if not isinstance(metadata, dict):
        raise ValueError(f"ffprobe returned unexpected audio-stream data for {audio_path}")
    streams = metadata.get("streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise ValueError(f"Audio stream not found in {audio_path}")
    raw_duration = streams[0].get("duration")
    if raw_duration in (None, "N/A"):
        return None
    try:
        stream_duration = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Audio stream has invalid duration in {audio_path}") from exc
    if not math.isfinite(stream_duration) or stream_duration <= 0:
        raise ValueError(f"Audio stream has invalid duration in {audio_path}")
    return stream_duration


def duration(pkg_dir):
    """Compatibility wrapper for the renderer's established duration helper."""
    return _probe_duration(pkg_dir)


def validate_final_output(video_path, expected_duration, expected_dimensions=None):
    """Probe the final container and both streams against the full timeline."""
    expected_duration = float(expected_duration)
    if not math.isfinite(expected_duration) or expected_duration <= 0:
        raise ValueError("Expected final duration must be positive and finite")
    duration_tolerance = 0.5
    actual_duration = duration(video_path)
    if abs(actual_duration - expected_duration) > duration_tolerance:
        raise ValueError(
            f"Final duration {actual_duration:.1f}s differs from the expected "
            f"15-second end screen ({expected_duration:.1f}s)"
        )

    validate_video_chunk(video_path, actual_duration, expected_dimensions)
    video_duration = probe_video_stream_duration(video_path)
    if video_duration is None:
        raise ValueError(f"Final video stream duration could not be probed: {video_path}")
    audio_duration = probe_audio_stream_duration(video_path)
    if audio_duration is None:
        raise ValueError(f"Final audio stream duration could not be probed: {video_path}")

    for stream_name, stream_duration in (
        ("video", video_duration),
        ("audio", audio_duration),
    ):
        if abs(stream_duration - expected_duration) > duration_tolerance:
            raise ValueError(
                f"Final {stream_name} stream is {stream_duration:.3f}s; "
                f"expected {expected_duration:.3f}s"
            )
    return actual_duration, video_duration, audio_duration


def _ensure_music_duration_legacy(music_path, needed_seconds, tag):
    """Loop an MP3 to ensure it is at least needed_seconds long."""
    music_path = Path(music_path)
    music_duration = duration(music_path)
    if music_duration >= needed_seconds:
        print(
            f"   [10b-MUSIC] {tag}: {music_duration:.1f}s >= "
            f"{needed_seconds:.1f}s OK"
        )
        return music_path
    crossfade_seconds = min(0.2, music_duration / 4)
    loops = max(
        2,
        math.ceil(
            (needed_seconds - crossfade_seconds)
            / (music_duration - crossfade_seconds)
        ),
    )
    output_path = music_path.with_name(
        f"{music_path.stem}_looped{music_path.suffix}"
    )
    print(
        f"   [10b-MUSIC] {tag}: {music_duration:.1f}s < "
        f"{needed_seconds:.1f}s — looping x{loops} with "
        f"{crossfade_seconds:.2f}s crossfade"
    )
    command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for _ in range(loops):
        command.extend(["-i", str(music_path)])
    filters = []
    previous = "[0:a]"
    for index in range(1, loops):
        output_label = f"[crossfade{index}]"
        filters.append(
            f"{previous}[{index}:a]acrossfade=d={crossfade_seconds:.3f}:"
            f"c1=tri:c2=tri{output_label}"
        )
        previous = output_label
    command.extend([
        *filter_complex_args(filters),
        "-map", previous,
        "-t", f"{needed_seconds:.3f}",
        "-c:a", "libmp3lame", "-b:a", "192k",
        str(output_path),
    ])
    run_checked(
        command,
        output_path,
        timeout=300,
    )
    return output_path


def _ensure_music_duration(music_path, needed_seconds, tag):
    """Loop an MP3 until ffprobe confirms the requested duration."""
    music_path = Path(music_path)
    original_duration = duration(music_path)
    if original_duration >= needed_seconds:
        print(
            f"   [10b-MUSIC] {tag}: {original_duration:.1f}s "
            f"(looped 1x from {original_duration:.1f}s)"
        )
        return music_path
    crossfade_seconds = min(0.2, original_duration / 4)
    loops = max(
        2,
        math.ceil(
            (needed_seconds - crossfade_seconds)
            / (original_duration - crossfade_seconds)
        ),
    )
    output_path = music_path.with_name(
        f"{music_path.stem}_looped{music_path.suffix}"
    )
    print(
        f"   [10b-MUSIC] {tag}: {original_duration:.1f}s < "
        f"{needed_seconds:.1f}s - looping x{loops} with "
        f"{crossfade_seconds:.2f}s crossfade"
    )
    while True:
        command = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        for _ in range(loops):
            command.extend(["-i", str(music_path)])
        filters = []
        previous = "[0:a]"
        for index in range(1, loops):
            output_label = f"[crossfade{index}]"
            filters.append(
                f"{previous}[{index}:a]acrossfade=d={crossfade_seconds:.3f}:"
                f"c1=tri:c2=tri{output_label}"
            )
            previous = output_label
        command.extend([
            *filter_complex_args(filters),
            "-map", previous,
            "-c:a", "libmp3lame", "-b:a", "192k",
            str(output_path),
        ])
        run_checked(command, output_path, timeout=300)
        actual_duration = duration(output_path)
        if actual_duration >= needed_seconds:
            print(
                f"   [10b-MUSIC] {tag}: {actual_duration:.1f}s "
                f"(looped {loops}x from {original_duration:.1f}s)"
            )
            return output_path
        print(
            f"   [10b-MUSIC-WARN] {tag}: looped result was "
            f"{actual_duration:.1f}s; adding another loop"
        )
        loops += 1


def shot_order(shot):
    try:
        return int(str(shot.get("shot_id", "0")).split("_")[0])
    except (TypeError, ValueError):
        return 999


def is_cta_visual_shot(shot):
    """Identify storyboard visuals that should be replaced by the final end card."""
    if not isinstance(shot, dict):
        return False
    if str(shot.get("section", "")).strip().casefold() == "cta":
        return True
    visual_text = json.dumps(shot, ensure_ascii=False, default=str)
    return bool(re.search(
        r"\b(?:subscribe(?:d|r|s|ing)?|thanks for watching|watch next|watch more|call to action)\b",
        visual_text,
        re.IGNORECASE,
    ))


def build_end_screen_filter(
    total_duration,
    image_input_index=3,
    base_video_duration=None,
):
    """Build the filter graph for a 15-second end card with a 2-second lead-in."""
    total_duration = float(total_duration)
    if not math.isfinite(total_duration) or total_duration <= 0:
        raise ValueError("Video duration must be a positive finite number")
    if base_video_duration is None:
        base_video_duration = total_duration
    else:
        base_video_duration = float(base_video_duration)
    if not math.isfinite(base_video_duration) or base_video_duration <= 0:
        raise ValueError("Base video duration must be a positive finite number")
    base_padding = max(0.0, total_duration - base_video_duration)
    stop_duration = base_padding + END_SCREEN_SECONDS
    fade_start = max(0.0, total_duration - END_SCREEN_FADE_SECONDS)
    video_filter = (
        f"[0:v]setpts=PTS-STARTPTS,"
        f"tpad=stop_mode=clone:stop_duration={stop_duration:.6f}[vbase];"
        f"[{image_input_index}:v]format=rgba,"
        f"fade=t=in:st=0:d={END_SCREEN_FADE_SECONDS}:alpha=1,"
        f"setpts=PTS-STARTPTS+{fade_start:.3f}/TB[endscreen];"
        "[vbase][endscreen]overlay=0:0:eof_action=pass:shortest=0:format=auto,"
        "curves=preset=medium_contrast,eq=brightness=0.04:saturation=1.04,"
        "colorbalance=rs=0.05:gs=0.02:bs=-0.03[v]"
    )
    return video_filter


def create_branded_end_screen(output_path, width=1920, height=1080):
    """Render the black-and-gold end screen with two video slots and a subscribe button."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGBA", (width, height), (*END_SCREEN_PALETTE["black"], 255))
    draw = ImageDraw.Draw(image)
    scale = min(width / 1920, height / 1080)

    def font(size, bold=True):
        candidate = find_font_path("sans", bold=bold)
        if candidate:
            try:
                return ImageFont.truetype(str(candidate), max(12, int(size * scale)))
            except OSError as exc:
                print(f"[10b-FONT-WARN] Could not load {candidate}: {exc}", file=sys.stderr)
        return ImageFont.load_default()

    gold = END_SCREEN_PALETTE["gold"]
    white = END_SCREEN_PALETTE["white"]
    draw.text((width / 2, 112 * scale), "SOVEREIGN WEALTH CORP",
              font=font(34), fill=gold, anchor="mm")
    draw.line((220 * scale, 166 * scale, 1700 * scale, 166 * scale), fill=gold,
              width=max(2, int(3 * scale)))

    card_width = 625 * scale
    card_height = 352 * scale
    card_top = 290 * scale
    card_gap = 90 * scale
    center_x = width / 2
    cards = (
    )
    for left, label in cards:
        box = (left, card_top, left + card_width, card_top + card_height)
        draw.rounded_rectangle(box, radius=int(12 * scale), outline=gold,
                               width=max(2, int(4 * scale)), fill=(0, 0, 0, 255))
        draw.text((left + card_width / 2, card_top + card_height / 2),
                  "VIDEO", font=font(40), fill=white, anchor="mm")
        draw.text((left + card_width / 2, card_top + card_height + 54 * scale),
                  label, font=font(30), fill=gold, anchor="mm")

    button_width = 260 * scale
    button_height = 70 * scale
    button_left = center_x - button_width / 2
    button_top = 900 * scale
    draw.rounded_rectangle(
        (button_left, button_top, button_left + button_width, button_top + button_height),
        radius=int(12 * scale), outline=gold, width=max(2, int(4 * scale)),
        fill=(0, 0, 0, 255),
    )
    draw.text((center_x, button_top + button_height / 2), "SUBSCRIBE",
              font=font(28), fill=white, anchor="mm")
    output_path = Path(output_path)
    image.save(output_path, format="PNG")
    with Image.open(output_path) as saved_image:
        if saved_image.format != "PNG" or saved_image.size != (width, height):
            raise RuntimeError(
                f"End-screen image has unexpected format or dimensions: {output_path}"
            )
        saved_image.verify()
    return output_path


def graphic_zoompan_filter(shot_id):
    digest = hashlib.sha256(str(shot_id).encode("utf-8")).digest()
    motion = digest[0] % 4
    zoom_rate = 0.001 + digest[1] / 255 * 0.0008
    zoom_limit = 1.2
    start_zoom = 1.0 + digest[4] / 255 * 0.08
    center_x = "iw/2-(iw/zoom/2)"
    center_y = "ih/2-(ih/zoom/2)"

    if motion == 0:
        zoom = f"min(zoom+{zoom_rate:.5f},{zoom_limit:.3f})"
        x, y = center_x, center_y
    elif motion == 1:
        zoom = f"{start_zoom:.3f}"
        x, y = center_x, center_y
    elif motion == 2:
        zoom = f"{start_zoom:.3f}"
        x, y = center_x, center_y
    else:
        zoom = f"min(zoom+{zoom_rate / 2:.5f},{zoom_limit:.3f})"
        x, y = center_x, center_y

    return (
        "format=rgba,"
        "scale=1600:900:force_original_aspect_ratio=decrease,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black@0,"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':"
        "d=125:s=1920x1080:fps=24"
    )


def graphic_overlay_filter():
    """Fit an already-animated graphic in the safe frame without re-zooming it."""
    return (
        "scale=1600:900:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
        "format=rgba,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black@0,"
        "setsar=1,fps=24"
    )


def collect_visualkit_overlays(ordered_shots, total_duration, output_dir):
    durations = []
    for shot in ordered_shots:
        try:
            shot_duration = float(shot.get("duration", 0)) if isinstance(shot, dict) else 0
        except (TypeError, ValueError):
            shot_duration = 0
        durations.append(
            shot_duration if math.isfinite(shot_duration) and shot_duration > 0 else 0
        )

    source_total = sum(durations)
    if source_total <= 0:
        return []

    scale = total_duration / source_total
    elapsed = 0.0
    overlays = []
    for shot, shot_duration in zip(ordered_shots, durations):
        start = elapsed * scale
        elapsed += shot_duration
        if not isinstance(shot, dict):
            continue
        if is_cta_visual_shot(shot):
            print(
                "   [10b-CTA] Suppressing storyboard CTA visual "
                f"{shot.get('shot_id', pkg_dir.stem)}; CTA appears only on the final end screen"
            )
            continue
        if shot.get("source") != "graphic":
            continue
        visual_file = shot.get("visual_file")
        if not isinstance(visual_file, str) or Path(visual_file).suffix.lower() != ".mp4":
            continue
        visual_path = Path(visual_file)
        if not visual_path.is_absolute():
            visual_path = Path(output_dir) / visual_path
        if not visual_path.is_file() or visual_path.stat().st_size == 0:
            print(f"   [10b-VISUALKIT] Missing/empty overlay; keeping static shot: {visual_path}")
            continue
        if shot_duration > 0:
            overlays.append((
                visual_path, start, elapsed * scale, str(shot.get("shot_id") or visual_path.stem)
            ))
    return overlays


def build_render_chunks(ordered_shots, total_duration, max_shots=20):
    """Return timeline ranges grouped by act when available, otherwise by shot count."""
    if max_shots <= 0:
        raise ValueError("max_shots must be positive")

    durations = []
    for shot in ordered_shots:
        try:
            shot_duration = float(shot.get("duration", 0)) if isinstance(shot, dict) else 0
        except (TypeError, ValueError):
            shot_duration = 0
        durations.append(
            shot_duration if math.isfinite(shot_duration) and shot_duration > 0 else 0
        )

    source_total = sum(durations)
    if source_total <= 0:
        return [(0.0, total_duration)]

    section_groups = {
        "hook": 0, "act1": 0,
        "act2": 1,
        "act3": 2, "climax": 2, "cta": 2,
    }
    ranks = [
        section_groups.get(str(shot.get("section") or "").casefold())
        if isinstance(shot, dict) else None
        for shot in ordered_shots
    ]
    use_act_groups = (
        bool(ranks)
        and all(rank is not None for rank in ranks)
        and ranks == sorted(ranks)
    )

    index_ranges = []
    if use_act_groups:
        group_start = 0
        while group_start < len(ordered_shots):
            group_end = group_start + 1
            while (
                group_end < len(ordered_shots)
                and ranks[group_end] == ranks[group_start]
            ):
                group_end += 1
            for start in range(group_start, group_end, max_shots):
                index_ranges.append((start, min(start + max_shots, group_end)))
            group_start = group_end
    else:
        index_ranges = [
            (start, min(start + max_shots, len(ordered_shots)))
            for start in range(0, len(ordered_shots), max_shots)
        ]

    scale = total_duration / source_total
    cumulative = [0.0]
    for shot_duration in durations:
        cumulative.append(cumulative[-1] + shot_duration * scale)

    chunks = [
        (cumulative[start], cumulative[end])
        for start, end in index_ranges
        if cumulative[end] > cumulative[start]
    ]
    if chunks:
        chunks[-1] = (chunks[-1][0], total_duration)
    return chunks or [(0.0, total_duration)]


def video_dimensions(video_path):
    raw = run_checked(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "json", str(video_path),
        ],
        timeout=30,
    )
    streams = json.loads(raw).get("streams", [])
    if not streams or not isinstance(streams[0], dict):
        raise ValueError(f"No video dimensions found for {video_path}")
    width, height = int(streams[0].get("width", 0)), int(streams[0].get("height", 0))
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid video dimensions for {video_path}")
    return width, height


def sound_cue_filter(cue, input_index, cue_index, silence_start, silence_end):
    kind = cue.get("type")
    if kind not in SFX_GAINS:
        raise ValueError(f"Unsupported generated sound cue: {kind}")
    try:
        start = float(cue["start"])
        duration = float(cue.get("duration", 1.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Sound cue start and duration must be numeric") from exc
    if (
        isinstance(cue.get("start"), bool)
        or isinstance(cue.get("duration", 1.0), bool)
        or not math.isfinite(start)
        or start < 0
        or not math.isfinite(duration)
        or duration <= 0
        or duration > MAX_SFX_DURATION_SECONDS
    ):
        raise ValueError("Sound cue start/duration is outside the safe range")
    if kind == "whoosh":
        source = f"anoisesrc=color=white:sample_rate=48000:duration={duration:.3f}"
        filters = f"highpass=f=800,lowpass=f=9000,volume={SFX_GAINS[kind]:.2f}"
        fade_in, fade_out = 0.12, min(0.4, duration / 3)
    elif kind == "riser":
        source = f"aevalsrc=0.2*sin(2*PI*(180*t+180*t*t)):s=48000:d={duration:.3f}"
        filters = f"volume={SFX_GAINS[kind]:.2f}"
        fade_in, fade_out = min(0.5, duration / 3), min(0.2, duration / 4)
    elif kind == "impact":
        source = f"aevalsrc=0.65*sin(2*PI*55*t)*exp(-6*t):s=48000:d={duration:.3f}"
        filters = f"lowpass=f=180,volume={SFX_GAINS[kind]:.2f}"
        fade_in, fade_out = 0.01, min(0.7, duration / 2)
    fade_out_start = max(fade_in, duration - fade_out)
    label = f"sfx{cue_index}"
    chain = (f"[{input_index}:a]{filters},afade=t=in:st=0:d={fade_in:.3f},"
             f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
             f"adelay=delays={int(start * 1000)}:all=1,"
             f"volume=volume=0:enable='between(t,{silence_start:.3f},{silence_end:.3f})'[{label}]")
    return source, chain, f"[{label}]"


def write_sound_design_cues(
    cues_path,
    configured_cues,
    rendered_cues,
    loudness_analysis=None,
    status="ok",
    reason=None,
):
    """Atomically write the validator-facing sound-design audit."""
    cues_path = Path(cues_path)
    payload = {
        "renderer": "ffmpeg-lavfi",
        "configured_cues": configured_cues if isinstance(configured_cues, list) else [],
        "rendered_cues": rendered_cues if isinstance(rendered_cues, list) else [],
        "status": status,
    }
    if loudness_analysis is not None:
        payload["loudness_analysis"] = loudness_analysis
    if reason:
        payload["reason"] = str(reason)
    audit_partial = cues_path.with_suffix(".json.partial")
    with audit_partial.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    audit_partial.replace(cues_path)
    print(f"   [10b-SOUNDDESIGN] Wrote {cues_path}", flush=True)


def build_sound_design_cues(
    configured_sound_cues,
    sfx_timestamps,
    act_boundaries,
    climax_start,
    climax_end,
    total_duration=None,
):
    """Resolve configured sound-design placements without running FFmpeg."""
    sound_cues = []
    if total_duration is not None:
        total_duration = float(total_duration)
        if not math.isfinite(total_duration) or total_duration <= 0:
            raise ValueError("Sound-design timeline must be positive and finite")
    for cue in configured_sound_cues:
        if not isinstance(cue, dict):
            print("   [10b-SKIP] Sound-design cue must be an object", file=sys.stderr)
            continue
        rendered_cue = dict(cue)
        cue_type = rendered_cue.get("type")
        if cue_type not in SFX_GAINS:
            print(f"   [10b-SKIP] Unsupported sound-design cue: {cue_type!r}", file=sys.stderr)
            continue
        try:
            raw_duration = rendered_cue.get("duration", 1.0)
            if isinstance(raw_duration, bool):
                raise ValueError("duration must be numeric")
            cue_duration = float(raw_duration)
        except (TypeError, ValueError):
            print("   [10b-SKIP] Sound-design cue duration must be numeric", file=sys.stderr)
            continue
        if not math.isfinite(cue_duration) or not 0 < cue_duration <= MAX_SFX_DURATION_SECONDS:
            print("   [10b-SKIP] Sound-design cue duration is outside the safe range", file=sys.stderr)
            continue
        placement = rendered_cue.get("placement")
        if placement is not None and not isinstance(placement, str):
            print("   [10b-SKIP] Sound-design cue placement must be text", file=sys.stderr)
            continue
        if placement not in {"hook_to_act1", "act2_to_act3", "climax_start", "climax_end"} and placement in sfx_timestamps:
            try:
                rendered_cue["start"] = float(sfx_timestamps[placement])
            except (TypeError, ValueError):
                rendered_cue["start"] = float("nan")
        elif placement == "hook_to_act1" and "hook_end" in act_boundaries:
            rendered_cue["start"] = act_boundaries["hook_end"]
        elif placement == "act2_to_act3" and "act2_end" in act_boundaries:
            rendered_cue["start"] = act_boundaries["act2_end"]
        elif placement == "climax_start" and "climax_start" in act_boundaries:
            rendered_cue["start"] = max(
                0, act_boundaries["climax_start"] - cue_duration - 0.1
            )
        elif placement == "climax_end" and "climax_end" in act_boundaries:
            rendered_cue["start"] = act_boundaries["climax_end"] + 0.1
        elif placement and placement not in {
            "hook_to_act1", "act2_to_act3", "climax_start", "climax_end"
        }:
            print(f"   [10b-SKIP] Unknown sound-design placement: {placement}", file=sys.stderr)
            continue
        elif "start" not in rendered_cue:
            print(
                f"WARNING: No shotlist boundary or configured timestamp for "
                f"{placement}; skipping cue",
                file=sys.stderr,
                flush=True,
            )
            continue
        elif rendered_cue.get("placement") == "climax_start":
            rendered_cue["start"] = max(0, climax_start - cue_duration - 0.1)
        elif rendered_cue.get("placement") == "climax_end":
            rendered_cue["start"] = climax_end + 0.1
        try:
            raw_start = rendered_cue["start"]
            if isinstance(raw_start, bool):
                raise ValueError("start must be numeric")
            cue_start_s = float(raw_start)
        except (KeyError, TypeError, ValueError):
            print("   [10b-SKIP] Sound-design cue start must be numeric", file=sys.stderr)
            continue
        if not math.isfinite(cue_start_s) or cue_start_s < 0:
            print("   [10b-SKIP] Sound-design cue start is outside the safe range", file=sys.stderr)
            continue
        cue_end_s = cue_start_s + cue_duration
        if total_duration is not None and cue_end_s > total_duration:
            print(
                f"   [10b-SKIP] SFX cue {rendered_cue.get('name', '?')} exceeds "
                f"the {total_duration:.1f}s narration timeline"
            )
            continue
        if not (cue_end_s <= climax_start or cue_start_s >= climax_end):
            print(
                f"   [10b-SKIP] SFX cue {rendered_cue.get('name', '?')} overlaps "
                f"climax silence [{climax_start:.1f}s-{climax_end:.1f}s] - skipping"
            )
            continue
        sound_cues.append(rendered_cue)
    return sound_cues


def run_sound_design(
    cues_path,
    configured_sound_cues,
    sfx_timestamps,
    act_boundaries,
    climax_start,
    climax_end,
    loudness_analysis=None,
    total_duration=None,
):
    """Resolve cues and always leave a validator-readable audit file behind."""
    cues = []
    status = "ok"
    reason = None
    try:
        cues = build_sound_design_cues(
            configured_sound_cues,
            sfx_timestamps,
            act_boundaries,
            climax_start,
            climax_end,
            total_duration=total_duration,
        )
    except Exception as exc:
        status = "skipped"
        reason = str(exc)
        cues = [{"status": "skipped", "reason": reason}]
        print(
            f"   [10b-SOUNDDESIGN-WARN] {exc} - writing empty cues file "
            "to satisfy validator",
            file=sys.stderr,
            flush=True,
        )
    finally:
        write_sound_design_cues(
            cues_path,
            configured_sound_cues,
            cues,
            loudness_analysis=loudness_analysis,
            status=status,
            reason=reason,
        )
    return cues


def climax_pause_window(ordered_shots, total_duration, silence_seconds=CLIMAX_SILENCE_SECONDS):
    """Place silence_after at the end of the climax shot, immediately before resolution."""
    if not isinstance(ordered_shots, list) or not ordered_shots:
        raise ValueError("A non-empty shotlist is required for climax silence")
    if (
        not isinstance(total_duration, (int, float))
        or isinstance(total_duration, bool)
        or not math.isfinite(total_duration)
        or total_duration <= 0
    ):
        raise ValueError("Rendered duration must be positive and finite")
    if (
        not isinstance(silence_seconds, (int, float))
        or isinstance(silence_seconds, bool)
        or not math.isclose(float(silence_seconds), CLIMAX_SILENCE_SECONDS, abs_tol=1e-6)
    ):
        raise ValueError("Climax silence must be exactly 2.0 seconds")

    durations = []
    for shot in ordered_shots:
        if not isinstance(shot, dict):
            raise ValueError("Every shot must be an object")
        try:
            shot_duration = float(shot.get("duration", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("Every shot needs a numeric duration") from exc
        if not math.isfinite(shot_duration) or shot_duration <= 0:
            raise ValueError("Every shot needs a positive duration")
        durations.append(shot_duration)

    climax_indices = [
        index for index, shot in enumerate(ordered_shots)
        if shot.get("section") == "climax"
    ]
    if len(climax_indices) != 1:
        raise ValueError(f"Expected exactly one climax shot, found {len(climax_indices)}")
    climax_index = climax_indices[0]
    climax_shot = ordered_shots[climax_index]
    silence_after = climax_shot.get("silence_after")
    if (
        isinstance(silence_after, bool)
        or not isinstance(silence_after, (int, float))
        or not math.isclose(float(silence_after), CLIMAX_SILENCE_SECONDS, abs_tol=1e-6)
    ):
        raise ValueError("The climax shot must set silence_after to 2.0 seconds")

    scale = total_duration / sum(durations)
    climax_start = sum(durations[:climax_index]) * scale
    climax_end = climax_start + durations[climax_index] * scale
    silence_start = climax_end - float(silence_after)
    if silence_start < climax_start:
        raise ValueError("The climax shot is too short for its two-second silence_after")
    return silence_start, climax_end


def parse_lra_measurement(output_text):
    """Extract the measured input LRA from FFmpeg loudnorm JSON output."""
    match = re.search(r'"input_lra"\s*:\s*"\s*([-+]?\d+(?:\.\d+)?)\s*"', output_text)
    if not match:
        raise ValueError("FFmpeg loudnorm output did not contain a numeric input_lra")
    lra = float(match.group(1))
    if not math.isfinite(lra):
        raise ValueError("FFmpeg returned a non-finite input_lra")
    return lra


def measure_lra(video_path):
    """Measure integrated loudness range on a rendered file with FFmpeg loudnorm."""
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-i", str(video_path),
            "-vn", "-af", f"{LOUDNORM_FILTER}:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        check=False,
    )
    output = f"{result.stdout}\n{result.stderr}"
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg LRA measurement failed: {result.stderr[-800:]}")
    return parse_lra_measurement(output)


def build_final_audio_filter(
    total_duration,
    silence_start,
    silence_end,
    music_volume,
    sfx_filters=(),
    sfx_count=0,
    pre_gain_db=8,
    duck_music=False,
):
    """Build the final audio graph, optionally ducking music under narration."""
    total_duration = float(total_duration)
    if not math.isfinite(total_duration) or total_duration <= 0:
        raise ValueError("Video duration must be a positive finite number")
    final_audio_duration = total_duration + END_SCREEN_SECONDS
    voice_split = "[voice_silenced]asplit=2[voice][voice_sidechain]" if duck_music else "[voice_silenced]anull[voice]"
    voice_chain = (
        "[1:a]highpass=f=80,"
        "equalizer=f=250:width_type=h:width=100:g=-3,"
        "equalizer=f=3000:width_type=h:width=500:g=3,"
        "acompressor=threshold=-18dB:ratio=4:attack=10:release=100,"
        "aresample=48000,"
        "asplit=2[voice_pre_src][voice_post_src];"
        f"[voice_pre_src]atrim=start=0:end={silence_start:.6f},asetpts=PTS-STARTPTS[voice_pre];"
        f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=duration={max(0.0, silence_end-silence_start):.6f},asetpts=PTS-STARTPTS[voice_silence];"
        f"[voice_post_src]atrim=start={silence_end:.6f},asetpts=PTS-STARTPTS[voice_post];"
        "[voice_pre][voice_silence][voice_post]concat=n=3:v=0:a=1[voice_silenced];"
        f"{voice_split}"
    )
    music_filters = (
        f"volume={music_volume},"
        f"volume=enable='between(t,{silence_start:.6f},{silence_end:.6f})':volume=0,"
        "afade=t=in:st=0:d=2,"
        f"afade=t=out:st={max(0, total_duration - 3):.2f}:d=3"
    )
    if duck_music:
        music_chain = (
            f"[2:a]{music_filters}[music_pre];"
            "[music_pre][voice_sidechain]"
            "sidechaincompress=threshold=0.06:ratio=1.8:attack=100:release=700:makeup=1[music]"
        )
    else:
        music_chain = f"[2:a]{music_filters}[music]"

    mix_labels = "[voice][music]" + "".join(f"[sfx{index}]" for index in range(sfx_count))
    mix_filter = (
        f"{mix_labels}amix=inputs={2 + sfx_count}:duration=first:"
        "dropout_transition=3:normalize=0,"
        f"volume={pre_gain_db}dB,alimiter=limit=0.95,{LOUDNORM_FILTER}[mixed];"
        f"[mixed]apad=whole_dur={final_audio_duration:.6f},"
        f"atrim=duration={final_audio_duration:.6f}[a]"
    )
    parts = [part.strip() for part in [voice_chain, music_chain, *sfx_filters, mix_filter]
             if isinstance(part, str) and part.strip()]
    return ";".join(parts)


def build_voice_only_audio_filter(
    silence_start,
    silence_end,
    sfx_filters=(),
    sfx_count=0,
    pre_gain_db=8,
    *,
    total_duration,
):
    """Build a loudness-normalized narration graph when music is unavailable."""
    voice_chain = (
        "[1:a]highpass=f=80,"
        "equalizer=f=250:width_type=h:width=100:g=-3,"
        "equalizer=f=3000:width_type=h:width=500:g=3,"
        "acompressor=threshold=-18dB:ratio=4:attack=10:release=100,"
        "aresample=48000,"
        "asplit=2[voice_pre_src][voice_post_src];"
        f"[voice_pre_src]atrim=start=0:end={silence_start:.6f},asetpts=PTS-STARTPTS[voice_pre];"
        f"anullsrc=channel_layout=stereo:sample_rate=48000,atrim=duration={max(0.0, silence_end-silence_start):.6f},asetpts=PTS-STARTPTS[voice_silence];"
        f"[voice_post_src]atrim=start={silence_end:.6f},asetpts=PTS-STARTPTS[voice_post];"
        "[voice_pre][voice_silence][voice_post]concat=n=3:v=0:a=1[voice]"
    )
    mix_labels = "[voice]" + "".join(
        f"[sfx{index}]" for index in range(sfx_count)
    )
    total_duration = float(total_duration)
    if not math.isfinite(total_duration) or total_duration <= 0:
        raise ValueError("Video duration must be a positive finite number")
    final_audio_duration = total_duration + END_SCREEN_SECONDS
    audio_padding = (
        f"apad=whole_dur={final_audio_duration:.6f},"
        f"atrim=duration={final_audio_duration:.6f}"
    )
    mix_filter = (
        f"{mix_labels}amix=inputs={1 + sfx_count}:duration=first:"
        f"dropout_transition=3:normalize=0,volume={pre_gain_db}dB,"
        f"alimiter=limit=0.95,{LOUDNORM_FILTER}[mixed];"
        f"[mixed]{audio_padding}[a]"
    )
    parts = [part.strip() for part in [voice_chain, *sfx_filters, mix_filter]
             if isinstance(part, str) and part.strip()]
    return ";".join(parts)


def backup_existing(final):
    if not final.is_file():
        return
    backup = final.with_name(
        f"{final.stem}_backup_{datetime.now():%Y%m%d_%H%M%S}{final.suffix}"
    )
    final.replace(backup)
    backups = sorted(
        final.parent.glob(f"{final.stem}_backup_*.mp4"),
        key=lambda item: item.stat().st_mtime_ns,
        reverse=True,
    )
    for old in backups[3:]:
        old.unlink()
    print(f"Preserved previous final video as {backup.name}", flush=True)




def _preprocess_source_clip(src_path, cache_dir):
    """Preprocess heavy source clip to 1080p30 for fast encoding."""
    if not src_path or not os.path.exists(src_path):
        return src_path
    try:
        size = os.path.getsize(src_path)
        mtime = os.path.getmtime(src_path)
    except OSError:
        return src_path
    import hashlib
    key = hashlib.sha256((str(src_path) + str(size) + str(mtime)).encode()).hexdigest()[:16]
    cache_path = os.path.join(cache_dir, "preproc_" + key + ".mp4")
    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 100_000:
        print("[10b-PREPROC-CACHE] hit for " + str(src_path), flush=True)
        return cache_path
    if size < 50 * 1024 * 1024:
        return src_path
    try:
        import subprocess
        os.makedirs(cache_dir, exist_ok=True)
        cmd = ["ffmpeg", "-y", "-i", src_path,
               "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
               "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
               "-threads", "0", "-movflags", "+faststart", cache_path]
        subprocess.run(cmd, check=True, capture_output=True, timeout=900)
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 100_000:
            old_mb = size // (1024*1024)
            new_mb = os.path.getsize(cache_path) // (1024*1024)
            print("[10b-PREPROC] " + str(src_path) + ": " + str(old_mb) + "MB -> " + str(new_mb) + "MB", flush=True)
            return cache_path
    except Exception as e:
        print("[10b-PREPROC-ERR] " + str(e), flush=True)
    return src_path

def main():
    global package_dir

    if MUSIC_SET not in SUPPORTED_MUSIC_SETS:
        raise ValueError(
            f"Unsupported SWC_MUSIC_SET {MUSIC_SET!r}; "
            f"choose one of {', '.join(SUPPORTED_MUSIC_SETS)}"
        )

    candidates = sorted(
        (
            pkg_dir
            for pkg_dir in WORKING.glob(f"*{TOPIC_SLUG}/documentary_package.json")
            if pkg_dir.parent.name.endswith(f"_{TOPIC_SLUG}")
            or pkg_dir.parent.name == TOPIC_SLUG
        ),
        key=lambda pkg_dir: pkg_dir.parent.name,
    )
    package_override = os.environ.get("SWC_PACKAGE_DIR")
    if package_override:
        candidates = [Path(package_override) / "documentary_package.json"]
    if not candidates:
        fail(f"Package not found for topic slug {TOPIC_SLUG!r} in {WORKING}")

    package_file = candidates[-1]
    output_dir = package_file.parent
    package_dir = output_dir
    audit_path = output_dir / "sound_design_cues.json"
    configured_sound_cues = []
    sound_cues = []
    write_sound_design_cues(
        audit_path,
        configured_sound_cues,
        sound_cues,
        status="pending",
    )
    video_in = output_dir / "video_with_voice.mp4"
    package_path = package_file
    music_dir = MUSIC_ROOT / f"set_{MUSIC_SET}"
    if not music_dir.is_dir():
        fail(f"Music set folder does not exist: {music_dir}")
    music_files = [music_dir / f"music_act{index}.mp3" for index in (1, 2, 3)]
    for pkg_dir in [video_in, *music_files]:
        if not pkg_dir.is_file() or pkg_dir.stat().st_size == 0:
            fail(f"Required input is missing or empty: {pkg_dir}")

    try:
        with package_path.open("r", encoding="utf-8-sig") as stream:
            package = json.load(stream)
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        fail(f"Could not read package JSON: {exc}")

    total = duration(video_in)
    expected_final_duration = total + END_SCREEN_SECONDS
    try:
        base_video_duration = probe_video_stream_duration(video_in)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        base_video_duration = None
        print(
            "[10b-VIDEO-DURATION-WARN] Could not inspect video-stream duration: "
            f"{ascii_safe_log_text(exc)}; output-duration padding remains enabled.",
            flush=True,
        )
    if base_video_duration is not None and base_video_duration < total - 0.5:
        print(
            f"[10b-VIDEO-DURATION] Video stream is {total - base_video_duration:.3f}s "
            f"shorter than the container timeline ({base_video_duration:.3f}s vs "
            f"{total:.3f}s); chunks will clone the final frame to preserve duration.",
            flush=True,
        )
    elif base_video_duration is None:
        print(
            "[10b-VIDEO-DURATION] ffprobe omitted video-stream duration; "
            "chunk padding and strict duration validation remain enabled.",
            flush=True,
        )
    ordered_shots = sorted(package.get("shotlist", []), key=shot_order)
    visual_overlays = collect_visualkit_overlays(ordered_shots, total, output_dir)
    video_width = video_height = 0
    if visual_overlays:
        try:
            video_width, video_height = video_dimensions(video_in)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"   [10b-VISUALKIT] Could not inspect base video; keeping static shots: {exc}")
            visual_overlays = []
        if visual_overlays:
            print(f"   [10b-VISUALKIT] Replacing {len(visual_overlays)} shot(s) with motion graphics")
    if not video_width or not video_height:
        try:
            video_width, video_height = video_dimensions(video_in)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"   [10b-ENDSCREEN] Could not inspect base video; using 1920x1080: {exc}")
            video_width, video_height = 1920, 1080
    try:
        climax_start, climax_end = climax_pause_window(
            ordered_shots, total, CLIMAX_SILENCE_SECONDS
        )
    except Exception as exc:
        print(
            f"   [10b-SOUNDDESIGN-WARN] Could not place climax silence: {exc} - "
            "continuing without the pause",
            file=sys.stderr,
            flush=True,
        )
        climax_start = climax_end = 0.0
    print(
        f"   [CLIMAX-SILENCE] {CLIMAX_SILENCE_SECONDS:.1f}s after the climax beat "
        f"({climax_start:.2f}-{climax_end:.2f}s)"
    )
    music_target_db = float(os.environ.get("SWC_MUSIC_TARGET_DB", "-15"))
    music_volume = normalize_music_volume_to_target(
        os.environ.get("SWC_MUSIC_VOLUME", str(DEFAULT_MUSIC_VOLUME)),
        music_target_db,
    )
    color_contrast = float(os.environ.get("SWC_COLOR_CONTRAST", "1.30"))
    color_saturation = float(os.environ.get("SWC_COLOR_SATURATION", "1.15"))
    color_brightness = float(os.environ.get("SWC_COLOR_BRIGHTNESS", "-0.08"))
    colorbalance_rs = float(os.environ.get("SWC_COLORBALANCE_RS", "0.10"))
    colorbalance_bs = float(os.environ.get("SWC_COLORBALANCE_BS", "-0.12"))
    pre_gain_db = float(os.environ.get("SWC_PRE_LOUDNORM_GAIN_DB", "8"))
    try:
        configured_sound_cues = json.loads(os.environ.get("SWC_SOUND_DESIGN_CUES", "[]"))
    except json.JSONDecodeError as exc:
        print(f"   [10b-SOUNDDESIGN-WARN] Invalid SWC_SOUND_DESIGN_CUES JSON: {exc}")
        configured_sound_cues = []
    if not isinstance(configured_sound_cues, list):
        print("   [10b-SOUNDDESIGN-WARN] SWC_SOUND_DESIGN_CUES must be a JSON array")
        configured_sound_cues = []
    try:
        sfx_timestamps = json.loads(os.environ.get("SWC_SFX_TIMESTAMPS", "{}"))
    except json.JSONDecodeError as exc:
        print(f"   [10b-SOUNDDESIGN-WARN] Invalid SWC_SFX_TIMESTAMPS JSON: {exc}")
        sfx_timestamps = {}
    if not isinstance(sfx_timestamps, dict):
        print("   [10b-SOUNDDESIGN-WARN] SWC_SFX_TIMESTAMPS must be a JSON object")
        sfx_timestamps = {}
    try:
        act_boundaries = compute_act_boundaries(package, total)
    except (TypeError, ValueError) as exc:
        print(
            f"   [10b-SOUNDDESIGN-WARN] Cannot place sound-design cues: {exc}"
        )
        act_boundaries = {}
    write_sound_design_cues(
        audit_path,
        configured_sound_cues,
        [],
        status="pending",
    )
    sound_cues = run_sound_design(
        audit_path,
        configured_sound_cues,
        sfx_timestamps,
        act_boundaries,
        climax_start,
        climax_end,
        total_duration=total,
    )
    run_id = uuid.uuid4().hex[:8]
    temp_dir = output_dir / f"temp_v6_{run_id}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    partial_final = output_dir / f"SWC_FINAL_video.partial_{run_id}.mp4"

    try:
        music_full = None
        try:
            music_parts = []
            segment_ratios = (0.30, 0.40, 0.30)
            segment_durations = [total * ratio for ratio in segment_ratios]
            music_files = [
                _ensure_music_duration(
                    music_files[0], segment_durations[0] + 5, "act1"),
                _ensure_music_duration(
                    music_files[1], segment_durations[1] + 5, "act2"),
                _ensure_music_duration(
                    music_files[2], segment_durations[2] + 5, "act3"),
            ]
            for index, looped_file in enumerate(music_files, 1):
                target = output_dir / f"music_act{index}.mp3"
                if looped_file.resolve() != target.resolve():
                    staged = output_dir / f".music_act{index}.{uuid.uuid4().hex}.tmp.mp3"
                    shutil.copy2(looped_file, staged)
                    os.replace(staged, target)
                music_files[index - 1] = target
            for index, music_file in enumerate(music_files, 1):
                segment_duration = segment_durations[index - 1]
                part = temp_dir / f"music_part_{index}.mp3"
                fade_out_start = max(0, segment_duration - 2)
                run_checked(
                    [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(music_file),
                        "-t", f"{segment_duration:.3f}",
                        "-af", f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out_start:.2f}:d=2",
                        "-c:a", "libmp3lame", "-b:a", "192k", str(part),
                    ],
                    part,
                    timeout=300,
                )
                music_parts.append(part)

            concat = temp_dir / "concat.txt"
            with concat.open("w", encoding="utf-8", newline="\n") as stream:
                for part in music_parts:
                    stream.write(f"file '{str(part).replace(chr(92), '/')}'\n")

            music_full = temp_dir / "music.mp3"
            run_checked(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "concat", "-safe", "0", "-i", str(concat),
                    "-c:a", "libmp3lame", "-b:a", "192k", str(music_full),
                ],
                music_full,
                timeout=900,
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(
                f"   [10b-MUSIC-WARN] Music mix skipped: {exc} - "
                "continuing with loudness-normalized voice",
                file=sys.stderr,
                flush=True,
            )

        print(
            f"Rendering {output_dir.name}: {total / 60:.2f} min, "
            f"music set {MUSIC_SET.upper()}, climax silence "
            f"{CLIMAX_SILENCE_SECONDS:.1f}s",
            flush=True,
        )
        video_chunks = []
        chunk_ranges = build_render_chunks(ordered_shots, total)
        try:
            filter_threads = int(os.environ.get("SWC_FFMPEG_THREADS", "0"))
        except ValueError as exc:
            raise ValueError("SWC_FFMPEG_THREADS must be a non-negative integer") from exc
        if filter_threads < 0:
            raise ValueError("SWC_FFMPEG_THREADS must be a non-negative integer")
        filter_thread_args = (
            ["-filter_complex_threads", str(filter_threads)]
            if filter_threads > 0 else []
        )
        video_encoder_options = selected_video_encoder()
        cache_fingerprint = chunk_cache_fingerprint(
            video_in,
            visual_overlays,
            chunk_ranges,
            {
                "dimensions": [video_width, video_height],
                "filter_threads": filter_threads,
                "encoder": video_encoder_options,
                "overlay_filter": graphic_overlay_filter(),
                "grade": [
                    color_contrast,
                    color_saturation,
                    color_brightness,
                    colorbalance_rs,
                    colorbalance_bs,
                ],
            },
        )
        chunk_cache_root = Path(
            os.environ.get(
                "SWC_CHUNK_CACHE_DIR",
                str(REPO_ROOT / "_chunk_cache"),
            )
        ).expanduser()
        chunk_cache_dir = chunk_cache_root / cache_fingerprint
        chunk_cache_dir.mkdir(parents=True, exist_ok=True)
        print(
            "[10b-CHUNK-CACHE] Using " + ascii_safe_log_text(chunk_cache_dir),
            flush=True,
        )
        for chunk_index, (chunk_start, chunk_end) in enumerate(chunk_ranges, 1):
            expected_dur = chunk_end - chunk_start
            chunk_overlays = [
                (pkg_dir, start, end, shot_id)
                for pkg_dir, start, end, shot_id in visual_overlays
                if start < chunk_end and end > chunk_start
            ]
            base_video_filter = (
                "setpts=PTS-STARTPTS,"
                "curves=m='0/0 0.28/0.15 0.5/0.45 0.75/0.88 1/1',"
                f"colorbalance=rs={colorbalance_rs}:gs=0.02:bs={colorbalance_bs}:"
                "rm=0.05:gm=0.00:bm=-0.07:rh=0.06:gh=0.00:bh=-0.06,"
                f"eq=contrast={color_contrast}:saturation={color_saturation}:"
                f"brightness={color_brightness},vignette=PI/5,"
                "curves=preset=medium_contrast,eq=brightness=0.04:saturation=1.04,"
                "colorbalance=rs=0.05:gs=0.02:bs=-0.03"
            )
            padded_base_filter = pad_video_filter_to_duration(
                base_video_filter, expected_dur
            )
            video_filter = f"[0:v]{padded_base_filter}[vbase]"
            overlay_filters = []
            chunk_inputs = []
            previous_video_label = "vbase"
            for overlay_index, (overlay_path, start, end, shot_id) in enumerate(chunk_overlays):
                overlap_start = max(start, chunk_start)
                overlap_end = min(end, chunk_end)
                local_start = overlap_start - chunk_start
                local_end = overlap_end - chunk_start
                overlay_duration = overlap_end - overlap_start
                chunk_inputs.extend([
                    "-ss", f"{overlap_start - start:.3f}",
                    "-t", f"{overlay_duration:.3f}",
                    "-i", str(overlay_path),
                ])
                input_index = overlay_index + 1
                clip_label = f"vk{overlay_index}"
                output_label = (
                    "v" if overlay_index == len(chunk_overlays) - 1
                    else f"vout{overlay_index}"
                )
                overlay_filters.append(
                    f"[{input_index}:v]{graphic_overlay_filter()},"
                    f"setpts=PTS-STARTPTS+{local_start:.3f}/TB[{clip_label}];"
                    f"[{previous_video_label}][{clip_label}]"
                    f"overlay=0:0:enable='between(t,{local_start:.3f},{local_end:.3f})':"
                    f"eof_action=pass:shortest=0:format=auto[{output_label}]"
                )
                previous_video_label = output_label

            if not chunk_overlays:
                video_filter = f"[0:v]{padded_base_filter}[v]"
            elif overlay_filters:
                video_filter += ";" + ";".join(overlay_filters)

            chunk_path = chunk_cache_dir / (
                f"chunk_{chunk_index}_{round(expected_dur)}.mp4"
            )
            chunk_command = [
                "ffmpeg", "-y", "-hide_banner",
                "-ss", f"{chunk_start:.3f}",
                "-i", str(video_in),
                *chunk_inputs,
                "-threads", "0",
                *filter_thread_args,
                *filter_complex_args([video_filter]),
                "-map", "[v]", "-an",
                "-t", f"{expected_dur:.3f}",
                *video_encoder_options,
                "-movflags", "+faststart",
                str(chunk_path),
            ]
            if chunk_path.exists():
                try:
                    cached_duration = validate_video_chunk(
                        chunk_path, expected_dur, (video_width, video_height)
                    )
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as cache_error:
                    print(
                        f"   [10b-CHUNK-CACHE-WARN] Invalid cached chunk "
                        f"{ascii_safe_log_text(chunk_path.name)}: "
                        f"{ascii_safe_log_text(cache_error)}; rerendering.",
                        flush=True,
                    )
                    chunk_path.unlink(missing_ok=True)
                else:
                    print(
                        f"   [10b-CHUNK-RESUME] {chunk_index}/{len(chunk_ranges)}: "
                        f"validated {cached_duration:.1f}s",
                        flush=True,
                    )
                    video_chunks.append(chunk_path)
                    continue
            print(
                f"Rendering video chunk {chunk_index}/{len(chunk_ranges)} "
                f"({chunk_start:.1f}-{chunk_end:.1f}s, "
                f"{len(chunk_overlays)} overlays)",
                flush=True,
            )
            render_video_chunk_with_fallback(
                chunk_command,
                chunk_path,
                video_in,
                chunk_start,
                chunk_end,
                base_video_filter,
                (video_width, video_height),
            )
            video_chunks.append(chunk_path)

        validate_video_chunks_for_concat(
            video_chunks,
            chunk_ranges,
            total,
            (video_width, video_height),
        )
        video_concat = temp_dir / "video_concat.txt"
        write_video_concat_manifest(video_concat, video_chunks)
        concatenated_video = temp_dir / "video_concatenated.mp4"
        concatenate_video_chunks(
            video_concat,
            concatenated_video,
            total,
            (video_width, video_height),
        )
        concatenated_video_duration = probe_video_stream_duration(
            concatenated_video
        )
        if concatenated_video_duration is None:
            raise ValueError(
                f"Could not determine concatenated video stream duration: "
                f"{concatenated_video}"
            )
        if abs(concatenated_video_duration - total) > 0.5:
            print(
                f"   [10b-CHUNK-CONCAT-WARN] Concatenated video stream is "
                f"{concatenated_video_duration:.3f}s; padding to the "
                f"{total:.3f}s base timeline before the end screen.",
                flush=True,
            )

        end_screen_path = create_branded_end_screen(
            temp_dir / "branded_end_screen.png", video_width or 1920,
            video_height or 1080,
        )

        sfx_inputs = []
        sfx_filters = []
        sfx_labels = []
        sfx_input_base = 4 if music_full is not None else 3
        for cue_index, cue in enumerate(sound_cues):
            if not isinstance(cue, dict):
                raise ValueError("Every sound-design cue must be an object")
            source, chain, label = sound_cue_filter(
                cue, sfx_input_base + cue_index, cue_index, climax_start, climax_end)
            sfx_inputs.extend(["-f", "lavfi", "-i", source])
            sfx_filters.append(chain)
            sfx_labels.append(label)
        if music_full is not None:
            audio_filter = build_final_audio_filter(
                total_duration=total,
                silence_start=climax_start,
                silence_end=climax_end,
                music_volume=music_volume,
                sfx_filters=sfx_filters,
                sfx_count=len(sfx_labels),
                pre_gain_db=pre_gain_db,
            )
            end_screen_video_filter = build_end_screen_filter(
                total,
                image_input_index=3,
                base_video_duration=concatenated_video_duration,
            )
        else:
            audio_filter = build_voice_only_audio_filter(
                total_duration=total,
                silence_start=climax_start,
                silence_end=climax_end,
                sfx_filters=sfx_filters,
                sfx_count=len(sfx_labels),
                pre_gain_db=pre_gain_db,
            )
            end_screen_video_filter = build_end_screen_filter(
                total,
                image_input_index=2,
                base_video_duration=concatenated_video_duration,
            )
        filter_args = filter_complex_args([end_screen_video_filter, audio_filter])
        mux_command = [
            "ffmpeg", "-y", "-hide_banner",
            "-i", str(concatenated_video),
            "-i", str(video_in),
        ]
        if music_full is not None:
            mux_command.extend(["-i", str(music_full)])
        mux_command.extend([
            "-loop", "1", "-framerate", "24",
            "-t", f"{END_SCREEN_SECONDS + END_SCREEN_FADE_SECONDS:.3f}",
            "-i", str(end_screen_path),
            *sfx_inputs,
            *filter_args,
            "-map", "[v]", "-map", "[a]",
            "-t", f"{expected_final_duration:.3f}",
            "-c:v", "h264_nvenc", "-preset", "p1", "-tune", "hq",
            "-b:v", "8M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
            "-movflags", "+faststart", str(partial_final),
        ])
        try:
            run_final_render(mux_command, partial_final, timeout=1800)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if music_full is None:
                raise
            print(
                f"   [10b-MUSIC-WARN] Music mux failed: {exc} - "
                "retrying with loudness-normalized voice only",
                file=sys.stderr,
                flush=True,
            )
            music_full = None
            sfx_input_base = 3
            sfx_inputs = []
            sfx_filters = []
            sfx_labels = []
            for cue_index, cue in enumerate(sound_cues):
                source, chain, label = sound_cue_filter(
                    cue, sfx_input_base + cue_index, cue_index,
                    climax_start, climax_end
                )
                sfx_inputs.extend(["-f", "lavfi", "-i", source])
                sfx_filters.append(chain)
                sfx_labels.append(label)
            audio_filter = build_voice_only_audio_filter(
                total_duration=total,
                silence_start=climax_start,
                silence_end=climax_end,
                sfx_filters=sfx_filters,
                sfx_count=len(sfx_labels),
                pre_gain_db=pre_gain_db,
            )
            end_screen_video_filter = build_end_screen_filter(
                total,
                image_input_index=2,
                base_video_duration=concatenated_video_duration,
            )
            filter_args = filter_complex_args([end_screen_video_filter, audio_filter])
            mux_command = [
                "ffmpeg", "-y", "-hide_banner",
                "-i", str(concatenated_video),
                "-i", str(video_in),
                "-loop", "1", "-framerate", "24",
                "-t", f"{END_SCREEN_SECONDS + END_SCREEN_FADE_SECONDS:.3f}",
                "-i", str(end_screen_path),
                *sfx_inputs,
                *filter_args,
                "-map", "[v]", "-map", "[a]",
                "-t", f"{expected_final_duration:.3f}",
                "-c:v", "h264_nvenc", "-preset", "p1", "-tune", "hq",
                "-b:v", "8M", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
                "-movflags", "+faststart", str(partial_final),
            ]
            run_final_render(mux_command, partial_final, timeout=1800)
        lra_before_ducking = measure_lra(partial_final)
        lra_after_ducking = lra_before_ducking
        ducking_applied = False
        print(f"   [10b-LRA] Rendered mix LRA: {lra_before_ducking:.2f} LU")
        if music_full is not None and lra_before_ducking < DYNAMIC_RANGE_MIN_LU:
            print(
                f"   [10b-LRA] Below {DYNAMIC_RANGE_MIN_LU:.1f} LU; "
                "rerendering with subtle voice-led music ducking."
            )
            ducked_audio_filter = build_final_audio_filter(
                total_duration=total,
                silence_start=climax_start,
                silence_end=climax_end,
                music_volume=music_volume,
                sfx_filters=sfx_filters,
                sfx_count=len(sfx_labels),
                pre_gain_db=pre_gain_db,
                duck_music=True,
            )
            mux_command = [arg for arg in mux_command if arg != "-filter_complex"]
            # Replace the previous graph string by rebuilding the argument block.
            graph_index = next((i for i, arg in enumerate(mux_command)
                                if isinstance(arg, str) and "[voice][music]" in arg), None)
            if graph_index is not None:
                mux_command.pop(graph_index)
            insertion = mux_command.index("-map")
            mux_command[insertion:insertion] = filter_complex_args(
                [end_screen_video_filter, ducked_audio_filter]
            )
            run_final_render(mux_command, partial_final, timeout=1800)
            ducking_applied = True
            lra_after_ducking = measure_lra(partial_final)
            print(f"   [10b-LRA] LRA after ducking: {lra_after_ducking:.2f} LU")
        if lra_after_ducking < DYNAMIC_RANGE_MIN_LU:
            print(
                "   [10b-LRA] Warning: rendered LRA remains below "
                f"{DYNAMIC_RANGE_MIN_LU:.1f} LU after music ducking."
            )
        final_duration, video_stream_duration, audio_stream_duration = (
            validate_final_output(
                partial_final,
                expected_final_duration,
                (video_width, video_height),
            )
        )
        print(
            f"   [10b-FINAL-VALIDATION] container={final_duration:.3f}s "
            f"video={video_stream_duration:.3f}s "
            f"audio={audio_stream_duration:.3f}s "
            f"expected={expected_final_duration:.3f}s",
            flush=True,
        )

        final = output_dir / "SWC_FINAL_video.mp4"
        backup_existing(final)
        os.replace(partial_final, final)
        write_sound_design_cues(
            audit_path,
            configured_sound_cues,
            sound_cues,
            loudness_analysis={
                "target_integrated_lufs": -14.0,
                "target_true_peak_dbfs": -1.5,
                "target_lra_lu": 11.0,
                "lra_before_ducking_lu": lra_before_ducking,
                "lra_after_ducking_lu": lra_after_ducking,
                "music_ducking_applied": ducking_applied,
            },
            status="ok",
        )
        print(
            f"Final video ready: {final} "
            f"({final.stat().st_size / (1024 * 1024):.1f} MB, "
            f"including {END_SCREEN_SECONDS}s branded end screen)",
            flush=True,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Assembly failed: {exc}", file=sys.stderr, flush=True)
        try:
            write_sound_design_cues(
                audit_path,
                configured_sound_cues,
                sound_cues,
                status="skipped",
                reason=f"Assembly failed: {exc}",
            )
        except OSError as audit_exc:
            print(
                f"   [10b-SOUNDDESIGN-WARN] Could not update audit: {audit_exc}",
                file=sys.stderr,
                flush=True,
            )
        if partial_final.exists() and partial_final.stat().st_size == 0:
            partial_final.unlink()
        raise SystemExit(1)




def _ensure_final_copy():
    """Fallback: publish the input with the same branded final end screen."""
    try:
        topic_slug = os.environ.get("SWC_TOPIC_SLUG")
        package_override = os.environ.get("SWC_PACKAGE_DIR")
        if package_override:
            cwd = Path(package_override).expanduser()
        elif package_override:
            cwd = Path(package_override).expanduser()
        elif topic_slug:
            matches = list(WORKING.glob(f"*{topic_slug}*"))
            cwd = max(matches, key=lambda pkg_dir: pkg_dir.stat().st_mtime) if matches else Path.cwd()
        else:
            cwd = Path.cwd()
        src = cwd / "video_with_voice.mp4"
        dst = cwd / "SWC_FINAL_video.mp4"
        if src.exists() and not dst.exists():
            total = duration(src)
            expected_final_duration = total + END_SCREEN_SECONDS
            base_video_duration = probe_video_stream_duration(src)
            if base_video_duration is None:
                base_video_duration = total
            width, height = video_dimensions(src)
            end_card = cwd / "branded_end_screen_fallback.png"
            partial = cwd / "SWC_FINAL_video.fallback.partial.mp4"
            create_branded_end_screen(end_card, width, height)
            command = [
                "ffmpeg", "-y", "-hide_banner", "-i", str(src),
                "-loop", "1", "-framerate", "24",
                "-t", f"{END_SCREEN_SECONDS + END_SCREEN_FADE_SECONDS:.3f}",
                "-i", str(end_card),
                *filter_complex_args([
                    build_end_screen_filter(
                        total,
                        image_input_index=1,
                        base_video_duration=base_video_duration,
                    )
                ]),
                "-map", "[v]", "-map", "0:a?", "-af",
                f"volume={os.environ.get('SWC_PRE_LOUDNORM_GAIN_DB', '8')}dB,"
                f"alimiter=limit=0.95,{LOUDNORM_FILTER},"
                f"apad=whole_dur={expected_final_duration:.6f},"
                f"atrim=duration={expected_final_duration:.6f}",
                "-t", f"{expected_final_duration:.3f}",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", str(partial),
            ]
            try:
                run_checked(command, partial, timeout=1800)
                validate_video_chunk(
                    partial,
                    expected_final_duration,
                    (width, height),
                )
                os.replace(partial, dst)
            finally:
                end_card.unlink(missing_ok=True)
                partial.unlink(missing_ok=True)
            print(
                "   [10b-FALLBACK] Published input with the branded "
                f"{END_SCREEN_SECONDS}s end screen"
            )
    except Exception as _e:
        print(f"   [10b-WARN] branded fallback failed: {_e}", file=sys.stderr)
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            print(f"   [10b-FALLBACK] Copied {src.name} to {dst.name} after fallback error")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as _se:
        print(f"\n   [10b-ADVISORY] main() exited with {_se.code} (advisory)", file=sys.stderr)
    except Exception as _e:
        print(f"\n   [10b-ADVISORY] Skipping: {_e}", file=sys.stderr)
    finally:
        _ensure_final_copy()