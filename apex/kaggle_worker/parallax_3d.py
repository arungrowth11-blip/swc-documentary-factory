from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps

from apex.core.schema import CameraMove


def _full_bleed_image(path: Path, width: int, height: int) -> Image.Image:
    with Image.open(path) as source:
        return ImageOps.fit(source.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS)


def _load_depth_anything(image: Image.Image) -> np.ndarray:
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    model_id = os.environ.get("APEX_DEPTH_ANYTHING_MODEL", "depth-anything/Depth-Anything-V2-Small-hf")
    processor = AutoImageProcessor.from_pretrained(model_id)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = AutoModelForDepthEstimation.from_pretrained(model_id)
    model.to(device)
    model.eval()
    inputs = processor(images=image, return_tensors="pt")
    inputs = {key: value.to(device) for key, value in inputs.items()}
    with torch.inference_mode():
        prediction = model(**inputs).predicted_depth
        prediction = torch.nn.functional.interpolate(
            prediction.unsqueeze(1), size=(image.height, image.width),
            mode="bicubic", align_corners=False,
        ).squeeze(0).squeeze(0)
        depth = prediction.detach().cpu().numpy().astype(np.float32)
    del model, processor, inputs, prediction
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    depth = np.nan_to_num(depth, nan=0.5, posinf=1.0, neginf=0.0)
    low, high = float(depth.min()), float(depth.max())
    if high - low < 1e-6:
        return np.full(depth.shape, 0.5, dtype=np.float32)
    return np.clip((depth - low) / (high - low), 0.0, 1.0).astype(np.float32)


def _bilinear_sample(image: np.ndarray, map_x: np.ndarray, map_y: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    x = np.clip(map_x, 0.0, width - 1.001)
    y = np.clip(map_y, 0.0, height - 1.001)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    wx = (x - x0)[..., None]
    wy = (y - y0)[..., None]
    top = image[y0, x0].astype(np.float32) * (1.0 - wx) + image[y0, x1].astype(np.float32) * wx
    bottom = image[y1, x0].astype(np.float32) * (1.0 - wx) + image[y1, x1].astype(np.float32) * wx
    return np.clip(top * (1.0 - wy) + bottom * wy, 0, 255).astype(np.uint8)


def _motion_parameters(move: CameraMove, progress: float, width: int, height: int) -> tuple[float, float, float]:
    centered = progress - 0.5
    if move == CameraMove.SLOW_DOLLY_IN:
        return 0.0, 0.0, 1.0 + progress * 0.085
    if move == CameraMove.SLOW_DOLLY_OUT:
        return 0.0, 0.0, 1.085 - progress * 0.085
    if move == CameraMove.ORBIT_LEFT:
        return centered * width * 0.045, math.sin(progress * math.pi) * height * 0.009, 1.075
    if move == CameraMove.ORBIT_RIGHT:
        return -centered * width * 0.045, math.sin(progress * math.pi) * height * 0.009, 1.075
    if move == CameraMove.PAN_HORIZONTAL:
        return centered * width * 0.06, 0.0, 1.09
    if move == CameraMove.TILT_REVEAL:
        return 0.0, -centered * height * 0.055, 1.09
    return 0.0, 0.0, 1.055


def render_depth_displacement(image_path: Path, out_mp4: Path, duration: float, move: CameraMove,
                              fps: int = 24, width: int = 1920, height: int = 1080,
                              *, depth_map: Optional[np.ndarray] = None,
                              ffmpeg: Optional[str] = None) -> Path:
    if duration <= 0 or fps < 1 or width < 64 or height < 64:
        raise ValueError("duration, fps, width, and height must be positive production values.")
    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError("ffmpeg is required to encode the depth-displacement parallax output.")
    base = np.asarray(_full_bleed_image(Path(image_path), width, height), dtype=np.uint8)
    if depth_map is None:
        depth = _load_depth_anything(Image.fromarray(base))
    else:
        from PIL import Image as PILImage
        depth_image = PILImage.fromarray(np.clip(depth_map * 255.0, 0, 255).astype(np.uint8))
        depth = np.asarray(depth_image.resize((width, height), PILImage.Resampling.BILINEAR), dtype=np.float32) / 255.0
    grid_x, grid_y = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
    centre_x, centre_y = (width - 1) / 2.0, (height - 1) / 2.0
    frame_count = max(1, int(round(duration * fps)))
    output = Path(out_mp4)
    output.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        [executable, "-nostdin", "-y", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
         "-frames:v", str(frame_count), "-an", "-c:v", "libx264", "-preset", "fast",
         "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps), "-movflags", "+faststart", str(output)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        if process.stdin is None:
            raise RuntimeError("Could not open FFmpeg raw-frame pipe.")
        for index in range(frame_count):
            progress = 0.0 if frame_count == 1 else index / (frame_count - 1)
            dx, dy, zoom = _motion_parameters(move, progress, width, height)
            local_x = grid_x - centre_x
            local_y = grid_y - centre_y
            depth_motion = 0.22 + 0.78 * depth
            map_x = centre_x + local_x / zoom - dx * depth_motion
            map_y = centre_y + local_y / zoom - dy * depth_motion
            frame = _bilinear_sample(base, map_x, map_y)
            process.stdin.write(frame.tobytes())
        process.stdin.close()
        stderr = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
        code = process.wait()
        if code != 0 or not output.is_file() or output.stat().st_size <= 0:
            raise RuntimeError(f"Depth displacement FFmpeg encoder failed: {stderr[-1000:]}")
    except BaseException:
        process.kill()
        process.wait()
        output.unlink(missing_ok=True)
        raise
    return output


def render_ffmpeg_fallback(image_path: Path, out_mp4: Path, duration: float, move: CameraMove,
                           fps: int = 24, width: int = 1920, height: int = 1080,
                           *, ffmpeg: Optional[str] = None) -> Path:
    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError("ffmpeg is required for the parallax fallback renderer.")
    output = Path(out_mp4)
    output.parent.mkdir(parents=True, exist_ok=True)
    if move in {CameraMove.ORBIT_LEFT, CameraMove.PAN_HORIZONTAL}:
        x_expr = "iw/2-(iw/zoom/2)+on*0.15"
        y_expr = "ih/2-(ih/zoom/2)"
    elif move in {CameraMove.ORBIT_RIGHT, CameraMove.TILT_REVEAL}:
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)+on*0.08"
    else:
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    zoom_expr = "1.055" if move == CameraMove.STATIC_LOCKED else "min(zoom+0.0008,1.085)"
    filter_graph = (
        f"scale={int(width*1.12)}:{int(height*1.12)}:force_original_aspect_ratio=increase,"
        f"crop={int(width*1.12)}:{int(height*1.12)},"
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':d=1:s={width}x{height}:fps={fps},"
        f"fps={fps},setsar=1,format=yuv420p"
    )
    completed = subprocess.run(
        [executable, "-nostdin", "-y", "-loglevel", "error", "-loop", "1", "-i", str(image_path),
         "-t", f"{duration:.3f}", "-vf", filter_graph, "-an", "-c:v", "libx264", "-preset", "fast",
         "-crf", "19", "-r", str(fps), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)],
        capture_output=True, text=True, check=False,
    )
    if completed.returncode != 0 or not output.is_file() or output.stat().st_size <= 0:
        raise RuntimeError(f"FFmpeg cinema motion fallback failed: {completed.stderr[-1000:]}")
    return output


def render_parallax(image_path: Path, out_mp4: Path, duration: float, move: CameraMove,
                    fps: int = 24, width: int = 1920, height: int = 1080,
                    *, cpu_test_mode: bool = False) -> dict[str, str]:
    if cpu_test_mode:
        path = render_ffmpeg_fallback(image_path, out_mp4, duration, move, fps, width, height)
        return {"path": str(path), "engine": "ffmpeg_cinema_motion", "depth_model": "not_loaded"}
    try:
        path = render_depth_displacement(image_path, out_mp4, duration, move, fps, width, height)
        return {"path": str(path), "engine": "depth_anything_v2_3d", "depth_model": os.environ.get(
            "APEX_DEPTH_ANYTHING_MODEL", "depth-anything/Depth-Anything-V2-Small-hf")}
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        path = render_ffmpeg_fallback(image_path, out_mp4, duration, move, fps, width, height)
        return {"path": str(path), "engine": "ffmpeg_cinema_motion", "fallback_reason": reason}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated Depth Anything V2 3D parallax renderer.")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--move", choices=[move.value for move in CameraMove], default=CameraMove.SLOW_DOLLY_IN.value)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--cpu-test-mode", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = render_parallax(args.image, args.out, args.duration, CameraMove(args.move),
            args.fps, args.width, args.height, cpu_test_mode=args.cpu_test_mode)
        print(json.dumps({"status": "complete", **report}, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "reason": f"{type(exc).__name__}: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
