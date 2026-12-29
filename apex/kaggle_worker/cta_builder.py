from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont

from apex.core.schema import CtaMode, EngineType, ShotSpec, ChannelConfig


def _find_cached_master(shot: ShotSpec, config: ChannelConfig, bundle_dir: Path,
                       out_dir: Optional[Path] = None) -> Optional[Path]:
    filename = Path(config.reusable_cta.master_clip_path).name
    candidates = [
        (Path(out_dir) / "reusable_cache" / filename) if out_dir is not None else Path(bundle_dir) / "assets" / "reusable" / filename,
        Path(bundle_dir) / "assets" / "reusable" / filename,
        Path(bundle_dir) / "assets" / "reusable" / "swc_cta_master_1080p24.mp4",
        Path(config.reusable_cta.master_clip_path),
    ]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def _make_cpu_seed(output: Path, prompt: str, width: int = 1920, height: int = 1080) -> Path:
    image = Image.new("RGB", (width, height), (11, 13, 16))
    draw = ImageDraw.Draw(image)
    draw.ellipse((width * .36, height * .18, width * .64, height * .68),
                 fill=(24, 31, 39), outline=(212, 175, 55), width=8)
    try:
        font = ImageFont.truetype("DejaVuSerif.ttf", 92)
    except OSError:
        font = ImageFont.load_default()
    draw.text((width * .45, height * .34), "SWC", font=font, fill=(232, 195, 130))
    draw.text((width * .08, height * .86), prompt[:120], fill=(212, 175, 55))
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG")
    return output


def _resolve_seed(shot: ShotSpec, config: ChannelConfig, bundle_dir: Path, out_dir: Path,
                  work_dir: Path, *, custom: bool, cpu_test_mode: bool) -> Path:
    if custom and shot.scene_prompt is None:
        raise RuntimeError(f"Custom CTA {shot.shot_id} has no scene_prompt.")
    key = shot.shot_id if custom else "cta_outro_master"
    candidates = [Path(bundle_dir) / "stills" / f"{key}.png", Path(out_dir) / "stills" / f"{key}.png"]
    if not custom:
        candidates.extend([
            Path(bundle_dir) / "assets" / "reusable" / "cta_outro_master_still.png",
            Path(bundle_dir) / "assets" / "reusable" / "cta_outro_master.png",
            Path(out_dir) / "reusable" / "cta_outro_master.png",
        ])
    for source in candidates:
        if source.is_file() and source.stat().st_size > 0:
            return source
    if cpu_test_mode:
        prompt = shot.scene_prompt.subject_and_action if custom and shot.scene_prompt else (
            config.reusable_cta.master_prompt.subject_and_action if config.reusable_cta.master_prompt else "Premium SWC obsidian and gold brand emblem"
        )
        return _make_cpu_seed(Path(work_dir) / "cta_test_seed" / f"{key}.png", prompt,
                              config.visual_bible.width, config.visual_bible.height)
    prompt = shot.scene_prompt if custom else config.reusable_cta.master_prompt
    if prompt is None:
        raise RuntimeError("Reusable CTA needs a seed still but the channel has no reusable_cta.master_prompt.")
    temporary_timeline = Path(work_dir) / "cta_flux_request" / "timeline.json"
    temporary_config = temporary_timeline.with_name("channel_config.json")
    payload = {
        "project_id": "cta_seed_build", "channel_id": config.channel_id, "topic": "Reusable CTA Master",
        "primary_lang": config.primary_lang, "secondary_langs": [], "visual_bible": config.visual_bible.model_dump(mode="json"),
        "tracks": {}, "shots": [{
            "shot_id": "S999", "act": "CTA", "mood": "cta", "engine": "parallax_25d",
            "start_sec": 0, "end_sec": 4, "narration_en": "Premium branded CTA still frame.",
            "scene_prompt": prompt.model_dump(mode="json"), "motion_data": {"needs_gpu_flux": True},
        }],
    }
    temporary_timeline.parent.mkdir(parents=True, exist_ok=True)
    temporary_timeline.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary_config.write_text(config.model_dump_json(indent=2), encoding="utf-8")
    result_dir = Path(work_dir) / "cta_flux_request" / "stills"
    command = [sys.executable, "-m", "apex.kaggle_worker.flux_local_nf4",
               "--timeline", str(temporary_timeline), "--config", str(temporary_config),
               "--out-dir", str(result_dir)]
    if custom:
        command.append("--skip-cta-master")
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"CTA seed generation via isolated FLUX subprocess failed: {completed.stderr[-1000:]}")
    seed = result_dir / "S999.png"
    if not seed.is_file() or seed.stat().st_size <= 0:
        raise RuntimeError("CTA seed subprocess completed without creating S999.png.")
    return seed


def _render_parallax(seed: Path, destination: Path, prompt: str, duration: float,
                     *, cpu_test_mode: bool) -> dict[str, Any]:
    from apex.core.schema import CameraMove

    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "apex.kaggle_worker.parallax_3d",
        "--image", str(seed), "--out", str(destination), "--duration", str(duration),
        "--move", CameraMove.SLOW_DOLLY_OUT.value, "--fps", "24", "--width", "1920", "--height", "1080"]
    if cpu_test_mode:
        command.append("--cpu-test-mode")
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0 or not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError(f"CTA parallax subprocess failed: {completed.stderr[-1000:]} {completed.stdout[-500:]}")
    try:
        report = json.loads(completed.stdout)
    except ValueError:
        report = {"engine": "parallax_3d", "stdout_tail": completed.stdout[-500:]}
    return report


def _hybrid_overlay(master_clip: Path, shot: ShotSpec, output: Path, duration: float) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to composite the hybrid CTA overlay.")
    width, height, fps = 1920, 1080, 24
    title = str(shot.motion_data.get("title") or "Continue the investigation")
    subtitle = str(shot.motion_data.get("subtitle") or "Subscribe for the next documentary")
    with tempfile.TemporaryDirectory(prefix="apex_cta_overlay_", dir=str(output.parent)) as temp_dir:
        root = Path(temp_dir)
        for frame in range(max(1, int(round(duration * fps)))):
            progress = frame / max(1, int(round(duration * fps)) - 1)
            canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(canvas)
            alpha = int(220 * min(1.0, progress * 8.0 + 0.05))
            left, top, right, bottom = int(width * .28), int(height * .76), int(width * .72), int(height * .91)
            draw.rounded_rectangle((left, top, right, bottom), radius=20,
                fill=(11, 13, 16, alpha), outline=(212, 175, 55, alpha), width=3)
            try:
                title_font = ImageFont.truetype("DejaVuSerif.ttf", 42)
                body_font = ImageFont.truetype("DejaVuSans.ttf", 22)
            except OSError:
                title_font = body_font = ImageFont.load_default()
            draw.text((left + 28, top + 20), title[:65], font=title_font, fill=(243, 238, 227, alpha))
            draw.text((left + 30, top + 82), subtitle[:90], font=body_font, fill=(212, 175, 55, alpha))
            canvas.save(root / f"overlay_{frame:06d}.png", format="PNG")
        completed = subprocess.run(
            [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(master_clip),
             "-framerate", str(fps), "-i", str(root / "overlay_%06d.png"),
             "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1:format=auto,format=yuv420p[v]",
             "-map", "[v]", "-an", "-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "fast",
             "-crf", "19", "-r", str(fps), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)],
            capture_output=True, text=True, check=False,
        )
        if completed.returncode != 0 or not output.is_file() or output.stat().st_size <= 0:
            raise RuntimeError(f"Hybrid CTA overlay compositing failed: {completed.stderr[-1000:]}")
    return output


def resolve_reusable_cta(shot: ShotSpec, config: ChannelConfig, bundle_dir: Path,
                         out_dir: Path, work_dir: Path, *, cpu_test_mode: bool = False) -> dict[str, Any]:
    bundle, output_root, work = Path(bundle_dir), Path(out_dir), Path(work_dir)
    reusable = config.reusable_cta
    force_custom = bool(shot.force_custom_cta)
    if force_custom and not reusable.allow_custom_override:
        raise RuntimeError("This channel configuration does not allow a per-video CTA override.")
    mode = CtaMode.CUSTOM_PER_VIDEO if force_custom else reusable.mode
    master = _find_cached_master(shot, config, bundle, output_root)
    if mode == CtaMode.REUSE_CACHED and not force_custom and master is not None:
        return {"path": str(master), "engine_used": "reusable_cta_cache", "fallback_used": False, "cache_hit": True}

    if mode == CtaMode.REUSE_CACHED and not reusable.auto_generate_once_if_missing and not force_custom:
        raise FileNotFoundError("Reusable CTA master is absent and auto_generate_once_if_missing is disabled.")
    if mode == CtaMode.REUSE_CACHED and reusable.auto_generate_once_if_missing and not force_custom:
        seed = _resolve_seed(shot, config, bundle, output_root, work, custom=False, cpu_test_mode=cpu_test_mode)
        filename = Path(reusable.master_clip_path).name
        cache_copy = output_root / "reusable_cache" / filename
        if not cache_copy.is_file() or cache_copy.stat().st_size <= 0:
            _render_parallax(seed, cache_copy, reusable.master_prompt.subject_and_action if reusable.master_prompt else "SWC brand outro",
                             shot.duration_sec, cpu_test_mode=cpu_test_mode)
        return {"path": str(cache_copy), "engine_used": "reusable_cta_master_build",
            "fallback_used": False, "cache_hit": False, "cache_copy": str(cache_copy)}

    if mode == CtaMode.HYBRID_OVERLAY and not force_custom:
        if master is None and not reusable.auto_generate_once_if_missing:
            raise FileNotFoundError("Hybrid CTA requires a cached master clip, but auto-generation is disabled.")
        if master is None:
            seed = _resolve_seed(shot, config, bundle, output_root, work, custom=False, cpu_test_mode=cpu_test_mode)
            cache_copy = output_root / "reusable_cache" / Path(reusable.master_clip_path).name
            if not cache_copy.is_file():
                _render_parallax(seed, cache_copy, "SWC hybrid CTA base", shot.duration_sec, cpu_test_mode=cpu_test_mode)
            master = cache_copy
        destination = work / "cta_hybrid" / f"{shot.shot_id}.mp4"
        result = _hybrid_overlay(master, shot, destination, shot.duration_sec)
        return {"path": str(result), "engine_used": "cta_hybrid_overlay", "fallback_used": False, "cache_hit": True}

    seed = _resolve_seed(shot, config, bundle, output_root, work, custom=True, cpu_test_mode=cpu_test_mode)
    destination = work / "cta_custom" / f"{shot.shot_id}.mp4"
    prompt = shot.scene_prompt.subject_and_action if shot.scene_prompt else shot.narration_en
    report = _render_parallax(seed, destination, prompt, shot.duration_sec, cpu_test_mode=cpu_test_mode)
    return {"path": str(destination), "engine_used": "cta_custom_parallax",
        "fallback_used": False, "cache_hit": False, "renderer": report.get("engine", "parallax_3d")}
