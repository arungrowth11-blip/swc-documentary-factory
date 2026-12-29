from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    env_vars: tuple[str, ...]
    category: str  # llm | vision | image_api | stock | compute | delivery


PROVIDER_SPECS: tuple[ProviderSpec, ...] = (
    # LLM Tournament & Director Providers
    ProviderSpec("gemini", ("GEMINI_API_KEY",), "llm"),
    ProviderSpec("github_models", ("GITHUB_TOKEN",), "llm"),
    ProviderSpec("cloudflare_llm", ("CF_ACCOUNT_ID", "CF_API_TOKEN"), "llm"),
    ProviderSpec("hf_router", ("HF_TOKEN",), "llm"),
    ProviderSpec("groq", ("GROQ_API_KEY",), "llm"),
    ProviderSpec("sambanova", ("SAMBANOVA_API_KEY",), "llm"),
    ProviderSpec("deepseek", ("DEEPSEEK_API_KEY",), "llm"),
    ProviderSpec("openrouter", ("OPENROUTER_API_KEY",), "llm"),
    ProviderSpec("mistral", ("MISTRAL_API_KEY",), "llm"),
    ProviderSpec("krutrim", ("KRUTRIM_API_KEY",), "llm"),
    ProviderSpec("nvidia_nim", ("NVIDIA_API_KEY",), "llm"),
    # Vision Director (QA Critic)
    ProviderSpec("gemini_vision", ("GEMINI_API_KEY",), "vision"),
    ProviderSpec("groq_vision", ("GROQ_API_KEY",), "vision"),
    ProviderSpec("sambanova_vision", ("SAMBANOVA_API_KEY",), "vision"),
    # Zero-VRAM Cinema Image APIs (primary before local Kaggle FLUX fallback)
    ProviderSpec("cloudflare_flux", ("CF_ACCOUNT_ID", "CF_API_TOKEN"), "image_api"),
    ProviderSpec("nvidia_flux", ("NVIDIA_API_KEY",), "image_api"),
    ProviderSpec("hf_inference", ("HF_TOKEN",), "image_api"),
    # Royalty-Free Stock Media
    ProviderSpec("pixabay", ("PIXABAY_API_KEY",), "stock"),
    ProviderSpec("coverr", ("COVERR_API_KEY",), "stock"),
    ProviderSpec("pexels_direct", ("PEXELS_API_KEY",), "stock"),
    ProviderSpec("pexels_apify", ("APIFY_TOKEN",), "stock"),
    # GPU Compute & Delivery
    ProviderSpec("kaggle", ("KAGGLE_USERNAME", "KAGGLE_KEY"), "compute"),
    ProviderSpec("telegram", ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"), "delivery"),
    ProviderSpec("youtube", ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"), "delivery"),
)


def is_provider_configured(spec: ProviderSpec, env: Optional[Dict[str, str]] = None) -> bool:
    source = env if env is not None else os.environ
    if spec.name == "github_models":
        return any(bool(source.get(name, "").strip()) for name in ("GITHUB_MODELS_TOKEN", "GITHUB_TOKEN"))
    return all(bool(source.get(var, "").strip()) for var in spec.env_vars)


def get_available_providers(category: str, env: Optional[Dict[str, str]] = None) -> List[str]:
    return [
        spec.name
        for spec in PROVIDER_SPECS
        if spec.category == category and is_provider_configured(spec, env=env)
    ]


def preflight_secrets_report(env: Optional[Dict[str, str]] = None) -> Dict[str, List[str]]:
    """Return configured providers by category without ever exposing secret values."""
    categories = ("llm", "vision", "image_api", "stock", "compute", "delivery")
    return {cat: get_available_providers(cat, env=env) for cat in categories}


def assert_minimum_production_secrets(env: Optional[Dict[str, str]] = None) -> None:
    report = preflight_secrets_report(env=env)
    errors: List[str] = []
    if len(report["llm"]) < 1:
        errors.append("At least 1 LLM provider secret is required (e.g., GEMINI_API_KEY, GITHUB_TOKEN, or GROQ_API_KEY).")
    if len(report["vision"]) < 1:
        errors.append("At least 1 Vision QA provider is required (GEMINI_API_KEY / GROQ_API_KEY / SAMBANOVA_API_KEY).")
    if len(report["stock"]) < 1:
        errors.append("At least 1 Stock source is required (PIXABAY_API_KEY / COVERR_API_KEY / APIFY_TOKEN / PEXELS_API_KEY).")
    if "kaggle" not in report["compute"]:
        errors.append("KAGGLE_USERNAME and KAGGLE_KEY are required for GPU Cinema Worker.")
    if errors:
        raise RuntimeError("Preflight secret check failed. Missing required providers\n- " + "\n- ".join(errors))
