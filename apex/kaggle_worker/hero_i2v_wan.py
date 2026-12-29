from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional


DEFAULT_TIMEOUT_SEC = 780


def _find_wan2gp_dir() -> Optional[Path]:
    candidates = []
    if os.environ.get("APEX_WAN2GP_DIR"):
        candidates.append(Path(os.environ["APEX_WAN2GP_DIR"]).expanduser())
    candidates.extend([Path("/kaggle/working/Wan2GP"), Path("/kaggle/working/Wan2GP/Wan2GP")])
    return next((path.resolve() for path in candidates if (path / "wgp.py").is_file()), None)


def _normalize_video(source: Path, output: Path, fps: int = 24, width: int = 1920, height: int = 1080) -> None:
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("ffmpeg and ffprobe are required to normalize Wan2GP output.")
    output.parent.mkdir(parents=True, exist_ok=True)
    rife = shutil.which("rife-ncnn-vulkan")
    if rife:
        with tempfile.TemporaryDirectory(prefix="apex_rife_i2v_", dir=str(output.parent)) as temp_dir:
            root = Path(temp_dir)
            input_frames, output_frames = root / "input_frames", root / "output_frames"
            input_frames.mkdir()
            output_frames.mkdir()
            probe = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=avg_frame_rate", "-of", "default=noprint_wrappers=1:nokey=1",
                str(source)], capture_output=True, text=True, check=False)
            source_rate = 0.0
            try:
                value = probe.stdout.strip()
                source_rate = float(value.split("/")[0]) / float(value.split("/")[1]) if "/" in value else float(value)
            except (ValueError, ZeroDivisionError):
                source_rate = 0.0
            if probe.returncode == 0 and source_rate > 0 and source_rate < fps - 0.5:
                extraction = subprocess.run([ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(source),
                    "-vf", f"fps=12,scale=960:540:force_original_aspect_ratio=increase,crop=960:540,setsar=1",
                    str(input_frames / "%08d.png")], capture_output=True, text=True, check=False)
                input_count = len(list(input_frames.glob("*.png")))
                if extraction.returncode == 0 and input_count >= 2:
                    duration_probe = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
                        capture_output=True, text=True, check=False)
                    try:
                        duration = float(duration_probe.stdout.strip())
                    except (ValueError, TypeError):
                        duration = input_count / 12.0
                    target_frames = max(2, int(round(duration * fps)))
                    interpolated = subprocess.run(
                        [rife, "-i", str(input_frames), "-o", str(output_frames),
                         "-n", str(target_frames), "-g", "0"],
                        capture_output=True, text=True, check=False,
                    )
                    if interpolated.returncode == 0 and len(list(output_frames.glob("*.png"))) >= target_frames:
                        encoded = subprocess.run(
                            [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-framerate", str(fps),
                             "-i", str(output_frames / "%08d.png"), "-frames:v", str(target_frames),
                             "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps={fps},setsar=1,format=yuv420p",
                             "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                             "-r", str(fps), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)],
                            capture_output=True, text=True, check=False,
                        )
                        if encoded.returncode == 0 and output.is_file() and output.stat().st_size > 0:
                            return
    filter_graph = (
        f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},fps={fps},setsar=1,format=yuv420p"
    )
    completed = subprocess.run(
        [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(source),
         "-vf", filter_graph, "-an", "-c:v", "libx264", "-preset", "fast",
         "-crf", "18", "-r", str(fps), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)],
        capture_output=True, text=True, check=False,
    )
    if completed.returncode != 0 or not output.is_file() or output.stat().st_size <= 0:
        raise RuntimeError(f"Wan2GP output normalization failed: {completed.stderr[-1000:]}")
    if source != output and source.suffix == ".rife.mp4":
        source.unlink(missing_ok=True)


def run_hero_i2v(image: Path, prompt: str, output: Path, duration: float, fps: int = 24,
                 *, timeout_sec: int = DEFAULT_TIMEOUT_SEC,
                 command_template: Optional[str] = None) -> dict[str, Any]:
    image, output = Path(image), Path(output)
    if not image.is_file() or image.stat().st_size <= 0:
        return {"status": "fallback_required", "reason": f"Hero seed frame is missing or empty: {image}"}
    if duration <= 0 or fps < 1:
        return {"status": "fallback_required", "reason": "Hero duration/fps settings are invalid."}
    wan_dir = _find_wan2gp_dir()
    template = command_template or os.environ.get("APEX_WAN2GP_HEADLESS_COMMAND", "")
    if not template:
        reason = "Wan2GP was not configured with a headless generation bridge. Set APEX_WAN2GP_HEADLESS_COMMAND to the pinned Wan2GP/mmgp batch launcher; the interactive wgp.py UI is not treated as a headless renderer."
        if wan_dir is None:
            reason = "Wan2GP/wgp.py was not found in APEX_WAN2GP_DIR or /kaggle/working/Wan2GP."
        return {"status": "fallback_required", "reason": reason}

    prompt_file = output.with_suffix(".prompt.txt")
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(prompt, encoding="utf-8")
    raw_output = output.with_name(output.stem + ".wan_raw.mp4")
    substitutions = {
        "wan_dir": str(wan_dir or Path.cwd()),
        "image": str(image.resolve()),
        "prompt": prompt,
        "prompt_file": str(prompt_file.resolve()),
        "output": str(raw_output.resolve()),
        "duration": str(duration),
        "fps": str(fps),
        "frames": str(max(1, int(round(duration * fps)))),
        "steps": os.environ.get("APEX_WAN2GP_STEPS", "4"),
        "profile": os.environ.get("APEX_WAN2GP_PROFILE", "4"),
    }
    try:
        command = [part.format(**substitutions) for part in shlex.split(template)]
    except (KeyError, ValueError) as exc:
        return {"status": "fallback_required", "reason": f"Invalid APEX_WAN2GP_HEADLESS_COMMAND template: {exc}"}
    if not command:
        return {"status": "fallback_required", "reason": "Wan2GP headless bridge command is empty."}
    env = os.environ.copy()
    env["APEX_WAN2GP_IMAGE"] = str(image.resolve())
    env["APEX_WAN2GP_PROMPT"] = prompt
    env["APEX_WAN2GP_OUTPUT"] = str(raw_output.resolve())
    try:
        completed = subprocess.run(
            command, cwd=str(wan_dir or Path.cwd()), env=env,
            capture_output=True, text=True, check=False, timeout=int(timeout_sec),
        )
    except subprocess.TimeoutExpired:
        raw_output.unlink(missing_ok=True)
        return {"status": "fallback_required", "reason": f"Wan2GP exceeded the {timeout_sec}s hard timeout."}
    except OSError as exc:
        return {"status": "fallback_required", "reason": f"Wan2GP subprocess could not start: {exc}"}
    if completed.returncode != 0 or not raw_output.is_file() or raw_output.stat().st_size <= 0:
        reason = f"Wan2GP failed (exit={completed.returncode}). stdout={completed.stdout[-500:]} stderr={completed.stderr[-1000:]}"
        raw_output.unlink(missing_ok=True)
        return {"status": "fallback_required", "reason": reason}
    try:
        _normalize_video(raw_output, output, fps=fps)
    except Exception as exc:
        raw_output.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
        return {"status": "fallback_required", "reason": f"Wan2GP output conversion failed: {type(exc).__name__}: {exc}"}
    raw_output.unlink(missing_ok=True)
    prompt_file.unlink(missing_ok=True)
    return {"status": "complete", "path": str(output), "engine": "wan2gp_mmgp_i2v",
            "fallback_used": False, "timeout_sec": timeout_sec,
            "stdout_tail": completed.stdout[-500:]}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated Wan2GP/mmgp image-to-video worker.")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--timeout-sec", type=int, default=DEFAULT_TIMEOUT_SEC)
    args = parser.parse_args(argv)
    result = run_hero_i2v(args.image, args.prompt, args.out, args.duration, args.fps, timeout_sec=args.timeout_sec)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
