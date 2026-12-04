"""Model discovery for LLM providers with 24-hour caching.

Provides ordered lists of available models per provider.
Falls back to known-good hardcoded lists if API discovery fails.

Usage:
    from factory.model_discovery import discover_models
    groq_models = discover_models("groq")    # returns ['openai/gpt-oss-120b', ...]
    gemini_models = discover_models("gemini")
    openrouter_models = discover_models("openrouter")
"""

import json
import os
import time
from pathlib import Path


CACHE_TTL_SECONDS = 24 * 3600

GROQ_FALLBACK = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]
GEMINI_FALLBACK = [
    "gemini-2.5-pro",
    "gemini-2.5-flash",
]
DEEPSEEK_FALLBACK = [
    "deepseek-v4-flash",
    "deepseek-v4-pro",
]
SAMBANOVA_FALLBACK = [
    "DeepSeek-V3.1",
    "Meta-Llama-3.3-70B-Instruct",
    "gpt-oss-120b",
]

MISTRAL_FALLBACK = [
    "mistral-small-latest",
    "mistral-large-latest",
    "open-mistral-nemo",
]
NVIDIA_FALLBACK = [
    "writer/palmyra-creative-122b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "meta/llama-3.3-70b-instruct",
    "mistralai/mistral-large-2-instruct",
]

OPENROUTER_FALLBACK = [
    "arcee-ai/trinity-large-preview:free",
    "minimax/minimax-m3",
    "openrouter/free",
]


def _cache_path(provider, cache_dir=None):
    base = Path(cache_dir) if cache_dir else Path(__file__).parent / "cache"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{provider}_models.json"


def _read_cache(provider, cache_dir=None):
    path = _cache_path(provider, cache_dir)
    if not path.is_file():
        return None
    try:
        age = time.time() - path.stat().st_mtime
        if age > CACHE_TTL_SECONDS:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list) and all(isinstance(x, str) for x in data):
            return data
        return None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _write_cache(provider, models, cache_dir=None):
    path = _cache_path(provider, cache_dir)
    try:
        path.write_text(json.dumps(models, indent=2), encoding="utf-8")
    except OSError:
        pass


def _discover_groq(cache_dir=None):
    cached = _read_cache("groq", cache_dir)
    if cached:
        return cached
    try:
        from openai import OpenAI
        client = OpenAI(
            api_key=os.environ.get("GROQ_API_KEY", ""),
            base_url="https://api.groq.com/openai/v1",
            timeout=10.0,
        )
        available = [m.id for m in client.models.list().data]
        priority = [
            "llama-3.3-70b-versatile",
            "llama-3.1-70b-versatile",
            "moonshotai/kimi-k2-instruct-0905",
            "meta-llama/llama-4-maverick-17b-128e-instruct",
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "qwen/qwen3-32b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
        ]
        ordered = [m for m in priority if m in available]
        for m in available:
            if m in ordered:
                continue
            low = m.lower()
            if any(skip in low for skip in ("whisper", "guard", "orpheus", "allam")):
                continue
            ordered.append(m)
        if not ordered:
            ordered = list(GROQ_FALLBACK)
        _write_cache("groq", ordered, cache_dir)
        return ordered
    except Exception as e:
        print(f"[model_discovery] groq discovery failed ({e}), using static fallback")
        return list(GROQ_FALLBACK)


def _discover_gemini(cache_dir=None):
    cached = _read_cache("gemini", cache_dir)
    if cached:
        return cached
    try:
        from google import genai
        client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY", ""))
        available = []
        for m in client.models.list():
            name = getattr(m, "name", "")
            if name.startswith("models/"):
                name = name[len("models/"):]
            if name:
                available.append(name)
        priority = ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash-exp"]
        ordered = [m for m in priority if m in available]
        for m in available:
            if m not in ordered and "gemini" in m.lower():
                ordered.append(m)
        if not ordered:
            ordered = list(GEMINI_FALLBACK)
        _write_cache("gemini", ordered, cache_dir)
        return ordered
    except Exception as e:
        print(f"[model_discovery] gemini discovery failed ({e}), using static fallback")
        return list(GEMINI_FALLBACK)


def _discover_deepseek(cache_dir=None):
    cached = _read_cache("deepseek", cache_dir)
    if cached:
        return cached
    ordered = list(DEEPSEEK_FALLBACK)
    _write_cache("deepseek", ordered, cache_dir)
    return ordered


def _discover_sambanova(cache_dir=None):
    cached = _read_cache("sambanova", cache_dir)
    if cached:
        return cached
    ordered = list(SAMBANOVA_FALLBACK)
    _write_cache("sambanova", ordered, cache_dir)
    return ordered


def _discover_mistral(cache_dir=None):
    cached = _read_cache("mistral", cache_dir)
    if cached:
        return cached
    try:
        import requests
        r = requests.get(
            "https://api.mistral.ai/v1/models",
            headers={"Authorization": "Bearer " + os.environ.get("MISTRAL_API_KEY", "")},
            timeout=10,
        )
        r.raise_for_status()
        payload = r.json()
        all_models = [entry.get("id", "") for entry in payload.get("data", [])]
        priority = ["mistral-large-latest", "mistral-small-latest",
                    "open-mistral-nemo", "open-mixtral-8x22b"]
        ordered = [m for m in priority if m in all_models]
        for m in all_models:
            if m not in ordered and not any(x in m.lower() for x in ("embed", "moderation")):
                ordered.append(m)
        if not ordered:
            ordered = list(MISTRAL_FALLBACK)
        _write_cache("mistral", ordered, cache_dir)
        return ordered
    except Exception as e:
        print(f"[model_discovery] mistral discovery failed ({e}), using static fallback")
        return list(MISTRAL_FALLBACK)


def _discover_nvidia(cache_dir=None):
    cached = _read_cache("nvidia", cache_dir)
    if cached:
        return cached
    ordered = list(NVIDIA_FALLBACK)
    _write_cache("nvidia", ordered, cache_dir)
    return ordered


def _discover_openrouter(cache_dir=None):
    cached = _read_cache("openrouter", cache_dir)
    if cached:
        return cached
    try:
        import requests
        r = requests.get("https://openrouter.ai/api/v1/models", timeout=10)
        r.raise_for_status()
        payload = r.json()
        all_models = [entry.get("id", "") for entry in payload.get("data", [])]
        free = [m for m in all_models if m.endswith(":free")]
        priority_patterns = [
            "qwen", "deepseek", "llama-3.3", "llama-4",
            "mistral", "gemma", "minimax",
        ]
        ordered = []
        for pat in priority_patterns:
            for m in free:
                if pat in m.lower() and m not in ordered:
                    ordered.append(m)
        for m in free:
            if m not in ordered:
                ordered.append(m)
        if not ordered:
            ordered = list(OPENROUTER_FALLBACK)
        _write_cache("openrouter", ordered, cache_dir)
        return ordered
    except Exception as e:
        print(f"[model_discovery] openrouter discovery failed ({e}), using static fallback")
        return list(OPENROUTER_FALLBACK)


def discover_models(provider, cache_dir=None):
    p = (provider or "").strip().lower()
    if p == "groq":
        return _discover_groq(cache_dir)
    if p == "gemini":
        return _discover_gemini(cache_dir)
    if p == "openrouter":
        return _discover_openrouter(cache_dir)
    if p == "deepseek":
        return _discover_deepseek(cache_dir)
    if p == "sambanova":
        return _discover_sambanova(cache_dir)
    if p == "mistral":
        return _discover_mistral(cache_dir)
    if p == "nvidia":
        return _discover_nvidia(cache_dir)
    return []


def clear_cache(provider=None, cache_dir=None):
    providers = ["groq", "gemini", "openrouter"] if provider is None else [provider]
    for p in providers:
        try:
            _cache_path(p, cache_dir).unlink(missing_ok=True)
        except OSError:
            pass