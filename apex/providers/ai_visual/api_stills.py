from __future__ import annotations

import base64
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional

import httpx

from apex.core.config_loader import load_channel_config
from apex.core.schema import (
    CameraMove, CinemaScenePrompt, DepthLayers, EngineType, MasterTimeline, MoodTag, ShotSpec, VisualBible,
)
from apex.core.vision_qa import VisionDirectorQA
from apex.providers.llm.router import FreeTierLLMRouter
from apex.core.secrets_registry import get_available_providers


class FreeImageAPIRouter:
    """Cloudflare/NVIDIA/Hugging Face still generator with quota circuit-breakers and Kaggle handoff."""

    PROVIDER_ORDER = ("cloudflare_flux", "nvidia_flux", "hf_inference")

    def __init__(self, *, http_client: Optional[httpx.Client] = None, env: Optional[dict[str, str]] = None,
                 vision_qa: Optional[VisionDirectorQA] = None, vision_router: Any = None,
                 repo_root: Optional[Path] = None) -> None:
        self.http = http_client or httpx.Client(timeout=httpx.Timeout(90.0, connect=15.0), follow_redirects=True)
        self._owns_client = http_client is None
        self.env = dict(os.environ if env is None else env)
        self.repo_root = Path(repo_root) if repo_root is not None else Path.cwd()
        self.available = set(get_available_providers("image_api", env=self.env))
        self.exhausted: set[str] = set()
        self.vision_qa = vision_qa or VisionDirectorQA()
        self.vision_router = vision_router or FreeTierLLMRouter(http_client=self.http, env=self.env)
        self.failures: list[str] = []

    def close(self) -> None:
        if self._owns_client:
            self.http.close()

    @staticmethod
    def _quota_error(response: httpx.Response) -> bool:
        body = response.text[:4000].casefold()
        return response.status_code in {401, 402, 403, 429} or any(
            phrase in body for phrase in ("daily quota", "quota exceeded", "neurons", "rate limit", "insufficient credits", "billing limit")
        )

    @staticmethod
    def _extract_image(response: httpx.Response) -> bytes:
        content_type = response.headers.get("content-type", "").casefold()
        raw = response.content
        if content_type.startswith("image/") or raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:3] == b"\xff\xd8\xff" or raw[:4] == b"RIFF":
            return raw
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError("Image API returned neither image bytes nor JSON.") from exc
        if isinstance(data, dict) and data.get("success") is False:
            raise RuntimeError("Image API response reported failure: " + json.dumps(data)[:500])
        encoded: Optional[str] = None
        if isinstance(data, dict):
            if isinstance(data.get("image"), str):
                encoded = data["image"]
            elif isinstance(data.get("images"), list) and data["images"]:
                first = data["images"][0]
                if isinstance(first, str):
                    encoded = first
                elif isinstance(first, dict):
                    encoded = first.get("image") or first.get("base64")
            elif isinstance(data.get("data"), list) and data["data"]:
                first = data["data"][0]
                if isinstance(first, dict):
                    encoded = first.get("b64_json") or first.get("image")
            elif isinstance(data.get("result"), dict):
                encoded = data["result"].get("image")
        if not encoded:
            raise RuntimeError("Image API JSON response did not contain a recognized base64 image field.")
        try:
            return base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Image API returned invalid base64 image data.") from exc

    def _post_cloudflare(self, prompt: str, negative_prompt: str, width: int, height: int) -> bytes:
        account, token = self.env.get("CF_ACCOUNT_ID", "").strip(), self.env.get("CF_API_TOKEN", "").strip()
        if not account or not token:
            raise RuntimeError("Cloudflare account credentials are not configured.")
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        response = self.http.post(url, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"prompt": prompt + "\nNegative prompt: " + negative_prompt, "width": width, "height": height})
        if self._quota_error(response):
            self.exhausted.add("cloudflare_flux")
        response.raise_for_status()
        return self._extract_image(response)

    def _post_nvidia(self, prompt: str, negative_prompt: str, width: int, height: int) -> bytes:
        token = self.env.get("NVIDIA_API_KEY", "").strip()
        if not token:
            raise RuntimeError("NVIDIA API credential is not configured.")
        url = self.env.get("NVIDIA_FLUX_ENDPOINT", "https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux.1-dev")
        response = self.http.post(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
            "Content-Type": "application/json"}, json={"prompt": prompt, "negative_prompt": negative_prompt,
            "width": width, "height": height, "steps": 4, "seed": 0})
        if self._quota_error(response):
            self.exhausted.add("nvidia_flux")
        response.raise_for_status()
        return self._extract_image(response)

    def _post_hf(self, prompt: str, negative_prompt: str, width: int, height: int) -> bytes:
        token = self.env.get("HF_TOKEN", "").strip()
        if not token:
            raise RuntimeError("Hugging Face token is not configured.")
        url = self.env.get("HF_FLUX_ENDPOINT", "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell")
        response = self.http.post(url, headers={"Authorization": f"Bearer {token}", "Accept": "image/png",
            "Content-Type": "application/json"}, json={"inputs": prompt + "\nNegative prompt: " + negative_prompt,
            "parameters": {"width": width, "height": height}})
        if self._quota_error(response):
            self.exhausted.add("hf_inference")
        response.raise_for_status()
        return self._extract_image(response)

    def _generate_bytes(self, prompt: str, negative_prompt: str, visual_bible: VisualBible) -> tuple[bytes, str]:
        methods = {
            "cloudflare_flux": self._post_cloudflare,
            "nvidia_flux": self._post_nvidia,
            "hf_inference": self._post_hf,
        }
        errors: list[str] = []
        for provider in self.PROVIDER_ORDER:
            if provider not in self.available or provider in self.exhausted:
                continue
            try:
                image = methods[provider](prompt, negative_prompt, visual_bible.width, visual_bible.height)
                if len(image) < 256:
                    raise RuntimeError("Image API returned an empty or truncated image payload.")
                return image, provider
            except (httpx.HTTPError, RuntimeError, ValueError, TypeError) as exc:
                errors.append(f"{provider}: {exc}")
                self.failures.append(errors[-1])
                if provider not in self.exhausted and isinstance(exc, httpx.HTTPStatusError):
                    if self._quota_error(exc.response):
                        self.exhausted.add(provider)
        raise RuntimeError("All configured free image APIs failed or exhausted quota: " + "; ".join(errors))

    @staticmethod
    def _cta_shot(timeline: MasterTimeline, config: Any) -> ShotSpec:
        prompt = config.reusable_cta.master_prompt
        if prompt is None:
            prompt = CinemaScenePrompt(
                subject_and_action="A premium channel emblem emerges from dark cinematic shadow.",
                environment_and_props="Minimalist dark obsidian studio with uncluttered end-screen negative space.",
                camera_lens_and_angle="Centered 50mm cinema lens, balanced symmetrical composition.",
                lighting_and_atmosphere="Warm gold rim light with restrained volumetric dust.",
                depth_layers=DepthLayers(foreground="Soft dark vignette near lens.",
                    midground="Sharp premium gold emblem in central frame.",
                    background="Deep obsidian gradient with gentle slate glow."),
                color_grade_notes="Deep obsidian black and restrained sovereign gold.",
                camera_move=CameraMove.SLOW_DOLLY_OUT,
            )
        return ShotSpec(shot_id="S999", act="CTA", mood=MoodTag.CTA, engine=EngineType.PARALLAX_25D,
            start_sec=0.0, end_sec=4.0, narration_en="Channel brand outro still.", scene_prompt=prompt)

    def generate_api_stills(self, timeline: MasterTimeline, work_dir: Path,
                            vision_qa: Optional[VisionDirectorQA] = None) -> dict[str, Any]:
        root = Path(work_dir)
        still_dir = root / "stills"
        still_dir.mkdir(parents=True, exist_ok=True)
        qa = vision_qa or self.vision_qa
        config = load_channel_config(timeline.channel_id, repo_root=self.repo_root)
        targets = [shot for shot in timeline.shots if shot.engine in {EngineType.PARALLAX_25D, EngineType.HERO_I2V}]
        requests: list[tuple[ShotSpec, str, bool]] = [(shot, shot.shot_id, False) for shot in targets]
        cta_master = self.repo_root / Path(config.reusable_cta.master_clip_path)
        needs_cta_master_build = bool(config.reusable_cta.auto_generate_once_if_missing and not cta_master.is_file())
        if needs_cta_master_build:
            requests.append((self._cta_shot(timeline, config), "cta_outro_master", True))

        pending: dict[str, str] = {}
        approved: dict[str, str] = {}
        approved_sources: dict[str, str] = {}
        retry_prompts: dict[str, str] = {}
        remaining = list(requests)
        for attempt in range(3):
            media_paths: dict[str, Path] = {}
            active: list[tuple[ShotSpec, str, bool, Path]] = []
            for shot, key, is_cta in remaining:
                if shot.scene_prompt is None:
                    pending[key] = "missing CinemaScenePrompt; generate locally with Kaggle FLUX-NF4"
                    continue
                prompt = shot.scene_prompt.compile_flux_prompt(timeline.visual_bible)
                if retry_prompts.get(key):
                    prompt += "\nDirector correction: " + retry_prompts[key]
                try:
                    data, provider = self._generate_bytes(prompt,
                        shot.scene_prompt.compile_negative_prompt(timeline.visual_bible), timeline.visual_bible)
                    output = still_dir / f"{key}.png"
                    temporary = output.with_name(output.name + ".tmp")
                    temporary.write_bytes(data)
                    temporary.replace(output)
                    media_paths[key] = output
                    active.append((shot, key, is_cta, output))
                    approved.setdefault(key, "")
                    approved[key] = str(output)
                    approved_sources[key] = provider
                except RuntimeError as exc:
                    pending[key] = str(exc)
            if not active:
                break
            if self.vision_router is None:
                for _shot, key, _cta, _path in active:
                    pending[key] = "image generated but Vision QA router is not configured"
                break
            mapped = qa.audit_shots_in_batches([entry[0] if entry[1] == entry[0].shot_id else
                entry[0].model_copy(update={"shot_id": "S999"}) for entry in active],
                {entry[0].shot_id if entry[1] == entry[0].shot_id else "S999": entry[3] for entry in active},
                timeline.visual_bible, self.vision_router, root / "stills_vision")
            retry: list[tuple[ShotSpec, str, bool]] = []
            for shot, key, is_cta, _path in active:
                qa_key = shot.shot_id if key == shot.shot_id else "S999"
                check = mapped.get(qa_key)
                if check is not None and check.passed:
                    pending.pop(key, None)
                elif attempt < 2:
                    retry_prompts[key] = check.fix_instruction if check else "Vision QA supplied no result; improve documentary relevance and visual quality."
                    retry.append((shot, key, is_cta))
                else:
                    pending[key] = check.fix_instruction if check else "Vision QA failed without a detailed reason."
            remaining = retry
        for shot in timeline.shots:
            key = shot.shot_id
            if shot.engine in {EngineType.PARALLAX_25D, EngineType.HERO_I2V}:
                if key in pending or key not in approved:
                    shot.motion_data = {**shot.motion_data, "needs_gpu_flux": True}
                else:
                    shot.asset_path = approved[key]
                    shot.motion_data = {**shot.motion_data, "needs_gpu_flux": False}
        if "cta_outro_master" in pending or ("cta_outro_master" not in approved and needs_cta_master_build):
            needs_cta_master_build = True
        return {"stills": approved, "stills_sources": approved_sources,
            "pending_gpu_flux_shots": [key for key in pending if key != "cta_outro_master"],
            "pending_reasons": pending, "needs_cta_master_build": needs_cta_master_build,
            "providers_exhausted": sorted(self.exhausted), "failures": list(self.failures)}
