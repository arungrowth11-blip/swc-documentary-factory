from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw

from apex.core.schema import ChannelConfig, EngineType, MasterTimeline


def _load_timeline(path: Path) -> MasterTimeline:
    return MasterTimeline.model_validate_json(Path(path).read_text(encoding="utf-8"))


def _load_config(path: Optional[Path], timeline: MasterTimeline) -> Optional[ChannelConfig]:
    if path is None:
        return None
    return ChannelConfig.model_validate_json(Path(path).read_text(encoding="utf-8"))


def _mock_image(path: Path, width: int, height: int, prompt: str) -> Path:
    image = Image.new("RGB", (width, height), (11, 13, 16))
    draw = ImageDraw.Draw(image)
    draw.ellipse((width * 0.28, height * 0.12, width * 0.72, height * 0.76), fill=(40, 54, 68), outline=(212, 175, 55), width=max(3, width // 400))
    draw.text((width * 0.08, height * 0.84), prompt[:120], fill=(232, 195, 130))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")
    return path


def _generation_dimensions(width: int, height: int) -> tuple[int, int]:
    ratio = width / height
    base = 1024
    if ratio >= 1:
        w = base
        h = max(256, round((w / ratio) / 16) * 16)
    else:
        h = base
        w = max(256, round((h * ratio) / 16) * 16)
    return w, h


def _generate_flux(prompt: str, negative_prompt: str, width: int, height: int) -> Image.Image:
    import torch
    from diffusers import FluxPipeline, FluxTransformer2DModel
    from transformers import BitsAndBytesConfig

    model_id = os.environ.get("APEX_FLUX_MODEL", "black-forest-labs/FLUX.1-schnell")
    quant = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )
    transformer = FluxTransformer2DModel.from_pretrained(
        model_id, subfolder="transformer", quantization_config=quant,
        torch_dtype=torch.float16, use_safetensors=True,
    )
    pipe = FluxPipeline.from_pretrained(
        model_id, transformer=transformer, torch_dtype=torch.float16, use_safetensors=True,
    )
    pipe.enable_model_cpu_offload()
    gen_width, gen_height = _generation_dimensions(width, height)
    try:
        result = pipe(
            prompt=prompt, height=gen_height, width=gen_width,
            num_inference_steps=4, guidance_scale=0.0,
            max_sequence_length=256,
        ).images[0]
    finally:
        del pipe, transformer
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    return result.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)


def _generate_realvis(prompt: str, negative_prompt: str, width: int, height: int) -> Image.Image:
    import torch
    from diffusers import StableDiffusionXLPipeline

    model_id = os.environ.get("APEX_REALVISXL_MODEL", "SG161222/RealVisXL_V4.0")
    pipe = StableDiffusionXLPipeline.from_pretrained(
        model_id, torch_dtype=torch.float16, use_safetensors=True, variant="fp16",
    )
    pipe.enable_model_cpu_offload()
    try:
        gen_width, gen_height = _generation_dimensions(width, height)
        result = pipe(
            prompt=prompt, negative_prompt=negative_prompt,
            width=gen_width, height=gen_height,
            num_inference_steps=28, guidance_scale=5.0,
        ).images[0]
    finally:
        del pipe
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    return result.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)


def generate_still(prompt: str, negative_prompt: str, width: int, height: int,
                   output: Path, *, mock_render: bool = False) -> dict[str, Any]:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if mock_render:
        _mock_image(output, width, height, prompt)
        return {"path": str(output), "model": "mock_cpu_test", "fallback_used": False}
    flux_error = ""
    try:
        image = _generate_flux(prompt, negative_prompt, width, height)
        model_name, fallback = "FLUX.1-schnell-NF4", False
    except Exception as exc:
        flux_error = f"{type(exc).__name__}: {exc}"
        try:
            image = _generate_realvis(prompt, negative_prompt, width, height)
            model_name, fallback = "RealVisXL_V4.0_FP16", True
        except Exception as fallback_exc:
            raise RuntimeError(
                "Local still generation failed for both FLUX-NF4 and RealVisXL. "
                f"FLUX error: {flux_error}; RealVisXL error: {type(fallback_exc).__name__}: {fallback_exc}"
            ) from fallback_exc
    temporary = output.with_name(output.name + ".tmp.png")
    image.save(temporary, format="PNG", optimize=True)
    temporary.replace(output)
    return {"path": str(output), "model": model_name, "fallback_used": fallback, "flux_error": flux_error}


def _cta_prompt(config: ChannelConfig) -> tuple[str, str]:
    prompt = config.reusable_cta.master_prompt
    if prompt is None:
        raise RuntimeError("Reusable CTA master build was requested but channel reusable_cta.master_prompt is absent.")
    return prompt.compile_flux_prompt(config.visual_bible), prompt.compile_negative_prompt(config.visual_bible)


def process_pending_stills(timeline: MasterTimeline, out_dir: Path, config: Optional[ChannelConfig] = None,
                           *, mock_render: bool = False, bundle_dir: Optional[Path] = None,
                           skip_cta_master: bool = False) -> dict[str, Any]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    records: dict[str, Any] = {}
    for shot in timeline.shots:
        if shot.motion_data.get("needs_gpu_flux") is not True:
            continue
        if shot.scene_prompt is None:
            records[shot.shot_id] = {"status": "error", "reason": "shot has no scene_prompt"}
            continue
        prompt = shot.scene_prompt.compile_flux_prompt(timeline.visual_bible)
        negative = shot.scene_prompt.compile_negative_prompt(timeline.visual_bible)
        try:
            records[shot.shot_id] = {"status": "complete", **generate_still(
                prompt, negative, timeline.visual_bible.width, timeline.visual_bible.height,
                output / f"{shot.shot_id}.png", mock_render=mock_render,
            )}
        except Exception as exc:
            records[shot.shot_id] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}

    if config is not None and config.reusable_cta.auto_generate_once_if_missing and not skip_cta_master:
        filename = Path(config.reusable_cta.master_clip_path).name
        bundled_master = Path(bundle_dir) / "assets" / "reusable" / filename if bundle_dir is not None else Path("__missing_cta_master__")
        bundled_seed = Path(bundle_dir) / "assets" / "reusable" / "cta_outro_master_still.png" if bundle_dir is not None else Path("__missing_cta_seed__")
        master_candidates = [
            output / "cta_outro_master.png",
            output / "reusable" / "cta_outro_master.png",
            bundled_seed,
        ]
        if not bundled_master.is_file() and not any(path.is_file() for path in master_candidates):
            prompt, negative = _cta_prompt(config)
            try:
                target = output / "reusable" / "cta_outro_master.png"
                records["cta_outro_master"] = {"status": "complete", **generate_still(
                    prompt, negative, timeline.visual_bible.width, timeline.visual_bible.height,
                    target, mock_render=mock_render,
                )}
            except Exception as exc:
                records["cta_outro_master"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
    return {"generated": records, "completed": sum(x.get("status") == "complete" for x in records.values()),
            "failed": sum(x.get("status") != "complete" for x in records.values())}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated FLUX-NF4 / RealVisXL still generator.")
    parser.add_argument("--timeline", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--mock-render", action="store_true")
    parser.add_argument("--bundle-dir", type=Path)
    parser.add_argument("--skip-cta-master", action="store_true")
    args = parser.parse_args(argv)
    try:
        timeline = _load_timeline(args.timeline)
        config = _load_config(args.config, timeline)
        report = process_pending_stills(timeline, args.out_dir, config, mock_render=args.mock_render,
            bundle_dir=args.bundle_dir, skip_cta_master=args.skip_cta_master)
        (args.out_dir / "flux_render_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0 if report["failed"] == 0 else 2
    except Exception as exc:
        print(json.dumps({"status": "error", "reason": f"{type(exc).__name__}: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
