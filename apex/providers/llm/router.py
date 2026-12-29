from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

import httpx

from apex.core.schema import DirectorCheckResult, VisualBible
from apex.core.secrets_registry import get_available_providers


class ProviderHttpError(RuntimeError):
    """HTTP failure that preserves safe response diagnostics for the calling router."""

    def __init__(self, provider: str, model: str, status_code: int, response_body: str) -> None:
        self.provider = provider
        self.model = model
        self.status_code = int(status_code)
        self.response_body = str(response_body or "")
        super().__init__(f"HTTP {self.status_code}: {self.response_body[:200]}")


class FreeTierLLMRouter:
    """Synchronous multi-provider LLM router with dynamic model discovery and full failover."""

    PROVIDERS: dict[str, dict[str, Any]] = {
        "gemini": {
            "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            "key_env": "GEMINI_API_KEY",
            "text": ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"],
            "vision": ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"],
            "interval": 1.5,
            "family": "gemini",
        },
        "github_models": {
            "endpoint": "https://models.github.ai/inference/chat/completions",
            "key_env": "GITHUB_TOKEN",
            "key_envs": ("GITHUB_MODELS_TOKEN", "GITHUB_TOKEN"),
            "text": ["openai/gpt-4o-mini", "meta/llama-3.3-70b-instruct", "mistral-ai/mistral-small-2503"],
            "vision": [],
            "interval": 1.5,
        },
        "groq": {
            "endpoint": "https://api.groq.com/openai/v1/chat/completions",
            "key_env": "GROQ_API_KEY",
            "text": ["qwen/qwen3.8-27b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
            "vision": ["meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct"],
            "interval": 1.5,
        },
        "sambanova": {
            "endpoint": "https://api.sambanova.ai/v1/chat/completions",
            "key_env": "SAMBANOVA_API_KEY",
            "text": ["Meta-Llama-3.3-70B-Instruct"],
            "vision": ["Llama-3.2-11B-Vision-Instruct"],
            "interval": 1.5,
        },
        "openrouter": {
            "endpoint": "https://openrouter.ai/api/v1/chat/completions",
            "key_env": "OPENROUTER_API_KEY",
            "text": [
                "deepseek/deepseek-r1-0528:free",
                "meta-llama/llama-3.3-70b-instruct:free",
                "qwen/qwen3-235b-a22b:free",
            ],
            "vision": ["qwen/qwen2.5-vl-72b-instruct:free"],
            "interval": 1.5,
        },
        "cloudflare_llm": {
            "endpoint": "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions",
            "key_env": "CF_API_TOKEN",
            "account_env": "CF_ACCOUNT_ID",
            "text": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/meta/llama-3.1-8b-instruct"],
            "vision": [],
            "interval": 1.5,
        },
        "hf_router": {
            "endpoint": "https://router.huggingface.co/v1/chat/completions",
            "key_env": "HF_TOKEN",
            "text": ["Qwen/Qwen2.5-72B-Instruct", "meta-llama/Llama-3.3-70B-Instruct"],
            "vision": [],
            "interval": 1.5,
        },
        "mistral": {
            "endpoint": "https://api.mistral.ai/v1/chat/completions",
            "key_env": "MISTRAL_API_KEY",
            "text": ["mistral-small-latest"],
            "vision": [],
            "interval": 1.5,
        },
        "nvidia_nim": {
            "endpoint": "https://integrate.api.nvidia.com/v1/chat/completions",
            "key_env": "NVIDIA_API_KEY",
            "text": ["meta/llama-3.3-70b-instruct"],
            "vision": [],
            "interval": 1.5,
        },
        "deepseek": {
            "endpoint": "https://api.deepseek.com/chat/completions",
            "key_env": "DEEPSEEK_API_KEY",
            "text": ["deepseek-chat"],
            "vision": [],
            "interval": 1.5,
        },
        "krutrim": {
            "endpoint": "https://cloud.olakrutrim.com/v1/chat/completions",
            "key_env": "KRUTRIM_API_KEY",
            "text": ["Krutrim-spectre-v2"],
            "vision": [],
            "interval": 1.5,
        },
    }
    PROVIDER_ORDER = (
        "gemini", "github_models", "groq", "openrouter", "deepseek",
        "cloudflare_llm", "mistral", "hf_router", "nvidia_nim", "sambanova", "krutrim",
    )
    TOURNAMENT_ORDER = PROVIDER_ORDER
    VISION_ORDER = ("gemini", "groq", "sambanova")

    def __init__(
        self,
        http_client: Optional[httpx.Client] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        min_interval_sec: Optional[float] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        model_overrides: Optional[Mapping[str, Sequence[str] | str]] = None,
        dynamic_gemini_discovery: bool = False,
        cache_dir: Optional[Path] = None,
        request_timeout: float = 90.0,
    ) -> None:
        if request_timeout <= 0:
            raise ValueError("request_timeout must be positive.")
        self.request_timeout = float(request_timeout)
        self.http = http_client or httpx.Client(
            timeout=httpx.Timeout(self.request_timeout, connect=min(10.0, self.request_timeout))
        )
        self._owns_client = http_client is None
        self.env = dict(os.environ if env is None else env)
        self.min_interval_sec, self.clock, self.sleep = min_interval_sec, clock, sleep
        self.cache_dir = Path(cache_dir) if cache_dir is not None else Path.cwd() / ".apex_cache"
        self.exhausted: set[str] = set()
        self.failure_diagnostics: list[dict[str, str]] = []
        self.last_successful_models: dict[str, str] = {}
        self._token_balance: dict[str, float] = {provider: 1.0 for provider in self.PROVIDERS}
        self._token_updated: dict[str, float] = {}
        self._models = {
            provider: {"text": list(spec["text"]), "vision": list(spec["vision"])}
            for provider, spec in self.PROVIDERS.items()
        }
        self.dead_models: dict[str, set[str]] = {provider: set() for provider in self.PROVIDERS}
        self._load_promoted_model_cache()
        for provider, models in (model_overrides or {}).items():
            if provider not in self.PROVIDERS:
                raise ValueError(f"Unsupported provider: {provider}")
            values = [models] if isinstance(models, str) else list(models)
            values = [str(model).strip() for model in values if str(model).strip()]
            if provider == "openrouter" and any(not model.endswith(":free") for model in values):
                raise ValueError("Every OpenRouter model ID must end with ':free'.")
            self._models[provider]["text"] = values
        if any(
            not model.endswith(":free")
            for model in self._models["openrouter"]["text"] + self._models["openrouter"]["vision"]
        ):
            raise ValueError("Every OpenRouter model ID must end with ':free'.")
        self.available = set(get_available_providers("llm", env=self.env))
        self._print_preflight()
        if dynamic_gemini_discovery and "gemini" in self.available:
            self._discover_provider_models("gemini", vision=False)

    @staticmethod
    def _gemini_model_allowed(model_id: str) -> bool:
        lower = str(model_id).casefold()
        excluded = (
            "tts", "audio", "image", "imagen", "veo", "embedding", "aqa",
            "bisheng", "robotics", "computer-use", "deep-research",
        )
        return not any(term in lower for term in excluded) and bool(re.search(r"(?:flash|pro)", lower))

    @staticmethod
    def _gemini_model_sort_key(model_id: str) -> tuple[Any, ...]:
        lower = str(model_id).casefold()
        family_rank = 0 if "flash-lite" in lower else 1 if "flash" in lower else 2
        match = re.search(r"gemini[-_]?([0-9]+(?:\.[0-9]+)*)", lower)
        version = tuple(int(part) for part in match.group(1).split(".")) if match else (0,)
        return family_rank, tuple(-part for part in version), lower

    @staticmethod
    def _groq_vision_model_allowed(model_id: str, item: Optional[Mapping[str, Any]] = None) -> bool:
        lower = str(model_id).casefold()
        if any(term in lower for term in ("whisper", "guard", "tts", "audio", "distil", "embed")):
            return False
        markers = (
            "llama-4-scout", "llama-4-maverick", "vision", "multimodal",
            "pixtral", "llava", "qwen2.5-vl", "qwen-vl",
        )
        if any(marker in lower for marker in markers):
            return True
        if not isinstance(item, Mapping):
            return False
        architecture = item.get("architecture")
        modality = architecture.get("modality", "") if isinstance(architecture, Mapping) else ""
        capabilities = item.get("capabilities", item.get("supported_modalities", []))
        if isinstance(capabilities, Mapping):
            capabilities = " ".join(str(key) for key, value in capabilities.items() if value)
        modality_text = " ".join([
            str(modality), str(item.get("modalities", "")), str(item.get("input_modalities", "")),
            str(capabilities), str(item.get("description", "")),
        ]).casefold()
        return any(marker in modality_text for marker in ("image", "vision", "multimodal"))

    def _models_cache_path(self) -> Path:
        return self.cache_dir / "models_cache.json"

    def _load_promoted_model_cache(self) -> None:
        path = self._models_cache_path()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            saved_at = float(payload.get("updated_at", payload.get("saved_at", 0)))
            if saved_at and saved_at < time.time() - 86400:
                return
            providers = payload.get("providers", {})
            if not isinstance(providers, Mapping):
                return
            for provider, by_kind in providers.items():
                if provider not in self._models or not isinstance(by_kind, Mapping):
                    continue
                for kind in ("text", "vision"):
                    values = by_kind.get(kind, [])
                    if not isinstance(values, list):
                        continue
                    valid: list[str] = []
                    for value in values:
                        model_id = str(value).strip()
                        if not model_id or model_id in valid:
                            continue
                        if provider == "openrouter" and not model_id.endswith(":free"):
                            continue
                        if provider == "gemini" and not self._gemini_model_allowed(model_id):
                            continue
                        if provider == "groq" and kind == "vision" and not self._groq_vision_model_allowed(model_id):
                            continue
                        valid.append(model_id)
                    if valid:
                        defaults = self._models[provider][kind]
                        self._models[provider][kind] = valid + [
                            model for model in defaults if model not in valid
                        ]
        except (OSError, ValueError, TypeError, AttributeError):
            return

    def _write_models_cache(self, provider: str) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._models_cache_path()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {}
        providers = payload.get("providers", {})
        if not isinstance(providers, dict):
            providers = {}
        providers[provider] = {
            "text": list(self._models[provider]["text"]),
            "vision": list(self._models[provider]["vision"]),
        }
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps({"updated_at": time.time(), "providers": providers}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)

    def _promote_model(self, provider: str, model: str, *, vision: bool) -> None:
        kind = "vision" if vision else "text"
        existing = self._models[provider][kind]
        self._models[provider][kind] = [model] + [
            candidate for candidate in existing
            if candidate != model and candidate not in self.dead_models[provider]
        ]
        self.last_successful_models[provider] = model
        self._write_discovery_cache(
            provider,
            text_models=list(self._models[provider]["text"]),
            vision_models=list(self._models[provider]["vision"]),
        )
        self._write_models_cache(provider)

    def _print_preflight(self) -> None:
        statuses = [
            f"{self.PROVIDERS[provider]['key_env']}="
            f"{'SET' if self.env.get(self.PROVIDERS[provider]['key_env'], '').strip() else 'MISSING'}"
            for provider in self.PROVIDER_ORDER
        ]
        print("[APEX LLM preflight] " + " ".join(statuses), flush=True)

    def close(self) -> None:
        if self._owns_client:
            self.http.close()

    def _api_key(self, provider: str) -> str:
        definition = self.PROVIDERS[provider]
        env_names = definition.get("key_envs", (definition["key_env"],))
        for env_name in env_names:
            value = self.env.get(env_name, "").strip()
            if value:
                return value
        raise RuntimeError(
            f"Provider {provider} is not configured: {' or '.join(env_names)} is missing."
        )

    def _paced(self, provider: str) -> None:
        interval = self.min_interval_sec
        if interval is None:
            interval = float(self.PROVIDERS[provider].get("interval", 1.5))
        if interval <= 0:
            return
        now = self.clock()
        updated = self._token_updated.get(provider, now)
        tokens = min(
            1.0,
            self._token_balance.get(provider, 1.0) + max(0.0, now - updated) / interval,
        )
        if tokens < 1.0:
            self.sleep((1.0 - tokens) * interval)
            now = self.clock()
            tokens = min(1.0, tokens + max(0.0, now - updated) / interval)
        self._token_balance[provider] = max(0.0, tokens - 1.0)
        self._token_updated[provider] = now

    def _provider_order(
        self, preferred: Optional[Sequence[str]], *, max_tokens: int = 0
    ) -> list[str]:
        if preferred is None:
            if max_tokens > 1000:
                high_output_order = (
                    "gemini", "github_models", "groq", "openrouter", "deepseek",
                    "cloudflare_llm", "mistral", "hf_router", "nvidia_nim", "sambanova", "krutrim"
                )
                return list(high_output_order) + [
                    provider for provider in self.PROVIDER_ORDER
                    if provider not in high_output_order
                ]
            return list(self.PROVIDER_ORDER)
        invalid = [provider for provider in preferred if provider not in self.PROVIDERS]
        if invalid:
            raise ValueError(f"Unknown LLM provider(s): {', '.join(invalid)}")
        # An explicit caller order is an intentional override of automatic high-output routing.
        return list(dict.fromkeys(list(preferred) + [p for p in self.PROVIDER_ORDER if p not in preferred]))

    @staticmethod
    def extract_json_payload(raw_text: str) -> dict[str, Any] | list[Any]:
        """Extract the largest JSON object/array, salvaging complete objects from truncated arrays."""
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("Model response does not contain JSON text.")

        cleaned = raw_text.lstrip("\ufeff")
        cleaned = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", cleaned, flags=re.I | re.S)
        cleaned = re.sub(r"(?im)^\s*`{3}[^\r\n]*\r?\n?", "", cleaned)
        cleaned = re.sub(r"(?m)^\s*`{3}\s*$", "", cleaned)
        cleaned = re.sub(r"(?im)^\s*~~~[^\r\n]*\r?\n?", "", cleaned)
        cleaned = re.sub(r"(?m)^\s*~~~\s*$", "", cleaned).strip()

        decoder = json.JSONDecoder()
        candidates: list[tuple[int, dict[str, Any] | list[Any]]] = []
        valid_array_starts: set[int] = set()
        for index, char in enumerate(cleaned):
            if char not in "[{":
                continue
            try:
                payload, consumed = decoder.raw_decode(cleaned[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, (dict, list)):
                candidates.append((consumed, payload))
                if char == "[" and isinstance(payload, list):
                    valid_array_starts.add(index)

        # Recover complete object members if an array is cut off mid-generation.
        for index, char in enumerate(cleaned):
            if char != "[" or index in valid_array_starts:
                continue
            recovered_items: list[dict[str, Any]] = []
            object_start: Optional[int] = None
            object_depth = 0
            array_depth = 1
            in_string = False
            escaped = False
            last_complete_end = index + 1
            cursor = index + 1
            while cursor < len(cleaned):
                current = cleaned[cursor]
                if in_string:
                    if escaped:
                        escaped = False
                    elif current == "\\":
                        escaped = True
                    elif current == '"':
                        in_string = False
                    cursor += 1
                    continue
                if current == '"':
                    in_string = True
                elif current == "[" and object_depth == 0:
                    array_depth += 1
                elif current == "]" and object_depth == 0:
                    array_depth -= 1
                    if array_depth == 0:
                        break
                elif current == "{":
                    if object_depth == 0 and array_depth == 1:
                        object_start = cursor
                    object_depth += 1
                elif current == "}" and object_depth:
                    object_depth -= 1
                    if object_depth == 0 and object_start is not None:
                        try:
                            item = json.loads(cleaned[object_start:cursor + 1])
                        except (TypeError, ValueError):
                            item = None
                        if isinstance(item, dict):
                            recovered_items.append(item)
                            last_complete_end = cursor + 1
                        object_start = None
                cursor += 1
            if recovered_items:
                candidates.append((last_complete_end - index, recovered_items))

        if candidates:
            return max(candidates, key=lambda item: item[0])[1]
        raise ValueError("No valid JSON object or array was found in model response.")

    @staticmethod
    def _safe_snippet(value: Any, limit: int = 200) -> str:
        text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
        text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)
        text = re.sub(
            r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)"
            r"\s*[:=]\s*[\"']?[^,\s\"'}]+",
            r"\1=[REDACTED]",
            text,
        )
        return re.sub(r"\s+", " ", text).strip()[:limit]

    def _record_failure(self, provider: str, model: str, exc: BaseException) -> dict[str, str]:
        status_code = getattr(exc, "status_code", None)
        if status_code is None:
            match = re.search(r"\bHTTP\s+(\d{3})\b", str(exc), flags=re.I)
            status_code = match.group(1) if match else None
        status = f"HTTP {status_code}" if status_code is not None else type(exc).__name__
        body = getattr(exc, "response_body", "") or str(exc)
        snippet = self._safe_snippet(body, 200) or type(exc).__name__
        line = (
            f"provider={provider} model={model or '<unknown>'} status={status} "
            f"exception={type(exc).__name__} snippet={snippet!r}"
        )
        item = {
            "provider": provider,
            "model": model or "<unknown>",
            "status": status,
            "exception": type(exc).__name__,
            "snippet": snippet,
            "line": line,
        }
        self.failure_diagnostics.append(item)
        print(f"[APEX LLM failure] {line}", file=sys.stderr, flush=True)
        return item

    @staticmethod
    def _active_model(item: Mapping[str, Any]) -> bool:
        if item.get("active") is False or item.get("enabled") is False:
            return False
        status = str(item.get("status", "")).casefold()
        return status not in {"inactive", "disabled", "deprecated", "retired", "unavailable"}

    @staticmethod
    def _catalog_items(payload: Any) -> list[Mapping[str, Any]]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, Mapping)]
        if not isinstance(payload, Mapping):
            return []
        items = payload.get("data") or payload.get("models") or payload.get("model_list") or []
        if isinstance(items, Mapping):
            items = list(items.values())
        return [item for item in items if isinstance(item, Mapping)] if isinstance(items, list) else []

    def _discovery_url(self, provider: str) -> str:
        if provider == "gemini":
            return "https://generativelanguage.googleapis.com/v1beta/models"
        endpoint = str(self.PROVIDERS[provider]["endpoint"])
        return re.sub(r"/chat/completions/?$", "/models", endpoint)

    def _filter_discovered_models(
        self,
        provider: str,
        items: list[Mapping[str, Any]],
        *,
        vision: bool,
    ) -> list[str]:
        selected: list[str] = []
        for item in items:
            if not self._active_model(item):
                continue
            model_id = str(item.get("id") or item.get("name") or "").strip()
            if provider == "gemini" and model_id.startswith("models/"):
                model_id = model_id.split("/", 1)[1]
            if not model_id:
                continue
            if provider == "gemini":
                methods = item.get("supportedGenerationMethods", item.get("supported_generation_methods", []))
                if not isinstance(methods, list) or "generateContent" not in methods:
                    continue
                identifiers = " ".join(str(item.get(field, "")) for field in ("id", "name")).casefold()
                excluded = (
                    "tts", "audio", "image", "imagen", "veo", "embedding", "aqa",
                    "bisheng", "robotics", "computer-use", "deep-research",
                )
                if any(term in identifiers for term in excluded):
                    continue
                if not self._gemini_model_allowed(model_id):
                    continue
            elif provider == "groq":
                lower = model_id.casefold()
                if vision:
                    if not self._groq_vision_model_allowed(model_id, item):
                        continue
                else:
                    if any(term in lower for term in ("whisper", "guard", "tts", "distil", "audio", "embed")):
                        continue
                    if not re.search(r"(?:llama-4|llama-3\.3|llama-3\.1|qwen|gpt-oss)", lower):
                        continue
            elif provider == "openrouter":
                # The suffix is a hard eligibility rule, not a preference.
                if not model_id.endswith(":free"):
                    continue
            elif provider in {"sambanova", "mistral", "nvidia_nim"}:
                capability_data = item.get("capabilities") or item.get("supported_generation_methods") or []
                if isinstance(capability_data, Mapping):
                    capability_data = " ".join(str(k) for k, value in capability_data.items() if value)
                capability_text = " ".join(
                    [model_id, str(item.get("description", "")), str(item.get("type", "")),
                     str(item.get("task", "")), str(capability_data)]
                ).casefold()
                explicit_chat_capability = any(
                    marker in capability_text
                    for marker in ("instruct", "chat", "chat_completion", "text-generation")
                )
                mistral_chat_family = (
                    provider == "mistral"
                    and model_id.casefold().startswith(("mistral-", "ministral-", "pixtral-", "codestral"))
                    and not any(blocked in model_id.casefold() for blocked in ("embed", "ocr", "moderation", "classifier"))
                )
                if not explicit_chat_capability and not mistral_chat_family:
                    continue
            if vision and provider not in {"gemini", "groq"}:
                modalities = item.get("architecture", {}).get("modality") if isinstance(item.get("architecture"), Mapping) else ""
                if not any(marker in str(modalities).casefold() for marker in ("image", "vision")):
                    continue
            if model_id not in selected:
                selected.append(model_id)
        if provider == "gemini":
            selected.sort(key=self._gemini_model_sort_key)
        return selected[:20]

    def _cache_path(self, provider: str) -> Path:
        return self.cache_dir / f"llm_models_{provider}.json"

    def _read_discovery_cache(self, provider: str, *, vision: bool) -> list[str]:
        path = self._cache_path(provider)
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if float(cached.get("saved_at", 0)) < time.time() - 86400:
                return []
            models = cached.get("models", {})
            if isinstance(models, list):
                values = models
            elif isinstance(models, Mapping):
                values = models.get("vision" if vision else "text", [])
            else:
                values = []
            values = [str(model) for model in values if isinstance(model, str) and model.strip()]
            if provider == "openrouter":
                values = [model for model in values if model.endswith(":free")]
            elif provider == "gemini":
                values = [model for model in values if self._gemini_model_allowed(model)]
                values.sort(key=self._gemini_model_sort_key)
            elif provider == "groq" and vision:
                values = [model for model in values if self._groq_vision_model_allowed(model)]
            return values[:20]
        except (OSError, ValueError, TypeError, AttributeError):
            return []

    def _write_discovery_cache(self, provider: str, *, text_models: list[str], vision_models: list[str]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._cache_path(provider)
        temporary = path.with_name(path.name + ".tmp")
        payload = {
            "provider": provider,
            "saved_at": time.time(),
            "models": {"text": text_models, "vision": vision_models},
        }
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)

    def _discover_provider_models(
        self, provider: str, *, vision: bool = False, force_refresh: bool = False
    ) -> list[str]:
        """Discover current chat-capable models, cached per provider for 24 hours."""
        cached = [] if force_refresh else self._read_discovery_cache(provider, vision=vision)
        if cached:
            return cached
        try:
            key = self._api_key(provider)
            if provider == "gemini":
                headers = {"x-goog-api-key": key, "User-Agent": "APEX-Studio-Engine/2.1"}
            else:
                headers = {
                    "Authorization": f"Bearer {key}",
                    "User-Agent": "APEX-Studio-Engine/2.1",
                    "Content-Type": "application/json",
                }
                if provider == "openrouter":
                    headers["HTTP-Referer"] = "https://github.com/arungrowth11-blip/swc-documentary-factory"
                    headers["X-Title"] = "APEX Studio Engine"
            response = self.http.get(
                self._discovery_url(provider),
                headers=headers,
                timeout=httpx.Timeout(self.request_timeout, connect=min(10.0, self.request_timeout)),
            )
            if response.status_code >= 400:
                raise ProviderHttpError(provider, "<model-discovery>", response.status_code, response.text)
            payload = response.json()
            items = self._catalog_items(payload)
            discovered = [
                model for model in self._filter_discovered_models(provider, items, vision=vision)
                if model not in self.dead_models[provider]
            ]
            if not discovered:
                return []
            current_text = self._read_discovery_cache(provider, vision=False)
            current_vision = self._read_discovery_cache(provider, vision=True)
            if vision:
                current_vision = discovered
                if provider == "gemini" and not current_text:
                    current_text = discovered
            else:
                current_text = discovered
                if provider == "gemini" and not current_vision:
                    current_vision = discovered
            self._write_discovery_cache(
                provider,
                text_models=current_text,
                vision_models=current_vision,
            )
            kind = "vision" if vision else "text"
            existing = self._models[provider][kind]
            self._models[provider][kind] = discovered + [
                model for model in existing
                if model not in discovered and model not in self.dead_models[provider]
            ]
            if provider == "gemini":
                self._models[provider]["text"] = list(current_text or discovered)
                self._models[provider]["vision"] = list(current_vision or discovered)
            self._write_models_cache(provider)
            return [model for model in discovered if model not in self.dead_models[provider]]
        except (httpx.HTTPError, OSError, ValueError, TypeError, RuntimeError) as exc:
            self._record_failure(provider, "<model-discovery>", exc)
            return []

    def _discover_gemini_models(self) -> None:
        """Backward-compatible Gemini discovery entry point."""
        self._discover_provider_models("gemini", vision=False)

    def _messages(
        self,
        system_prompt: str,
        user_prompt: str,
        image_data: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        content: Any = user_prompt
        if image_data:
            content = [
                {"type": "text", "text": user_prompt},
                {"type": "image_url", "image_url": {"url": image_data}},
            ]
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content},
        ]

    @staticmethod
    def _is_output_token_budget_limit(status_code: int, response_body: str) -> bool:
        if status_code not in (429, 413):
            return False
        body = str(response_body or "").casefold()
        return any(marker in body for marker in (
            "output tokens per minute", "otpm", "request too large", "tokens per minute",
        ))

    def _request_provider(
        self,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float,
        max_tokens: int,
        image_bytes: Optional[bytes] = None,
        mime_type: str = "image/jpeg",
        expect_json: bool = False,
    ) -> str:
        if provider == "openrouter" and not model.endswith(":free"):
            raise ValueError("Every OpenRouter model ID must end with ':free'.")
        api_key = self._api_key(provider)
        self._paced(provider)
        definition = self.PROVIDERS[provider]
        if definition.get("family") == "gemini":
            url = definition["endpoint"].format(model=model)
            parts = [{"text": user_prompt}]
            if image_bytes is not None:
                parts.append({
                    "inline_data": {
                        "mime_type": mime_type,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    }
                })
            generation_config = {"temperature": temperature, "maxOutputTokens": max_tokens}
            if expect_json:
                generation_config["responseMimeType"] = "application/json"
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": generation_config,
            }
            headers = {
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
                "User-Agent": "APEX-Studio-Engine/2.1",
            }
        else:
            url = definition["endpoint"].format(
                account_id=self.env.get(definition.get("account_env", ""), ""),
                model=model,
            )
            image_url = (
                f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"
                if image_bytes is not None else None
            )
            payload = {
                "model": model,
                "messages": self._messages(system_prompt, user_prompt, image_url),
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "APEX-Studio-Engine/2.1",
            }
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://github.com/arungrowth11-blip/swc-documentary-factory"
                headers["X-Title"] = "APEX Studio Engine"
        last_response: Optional[httpx.Response] = None
        gemini_json_mode_retried = False
        for attempt in range(3):
            try:
                response = self.http.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=httpx.Timeout(self.request_timeout, connect=min(10.0, self.request_timeout)),
                )
            except httpx.RequestError as exc:
                raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
            last_response = response
            if (
                provider == "gemini" and expect_json and response.status_code == 400
                and not gemini_json_mode_retried
                and "responseMimeType" in payload.get("generationConfig", {})
            ):
                error_text = response.text.casefold()
                if "responsemimetype" in error_text or "response mime type" in error_text:
                    payload["generationConfig"].pop("responseMimeType", None)
                    gemini_json_mode_retried = True
                    continue
            if response.status_code in (401, 402, 403):
                self.exhausted.add(provider)
                raise ProviderHttpError(provider, model, response.status_code, response.text)
            if self._is_output_token_budget_limit(response.status_code, response.text):
                # OTPM / oversized-output responses are deterministic for this payload.
                # Do not sleep or retry the same max_tokens request; let generate_text fail over.
                raise ProviderHttpError(provider, model, response.status_code, response.text)
            if response.status_code == 429 and provider == "openrouter":
                raise ProviderHttpError(provider, model, response.status_code, response.text)
            if response.status_code in (429, 503):
                if attempt < 2:
                    self.sleep(min(2 ** attempt, 4))
                    continue
                if not (provider == "openrouter" and response.status_code == 429):
                    self.exhausted.add(provider)
                raise ProviderHttpError(provider, model, response.status_code, response.text)
            if response.status_code >= 400:
                raise ProviderHttpError(provider, model, response.status_code, response.text)
            try:
                data = response.json()
                if definition.get("family") == "gemini":
                    return str(data["candidates"][0]["content"]["parts"][0]["text"])
                return str(data["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise RuntimeError(
                    f"InvalidProviderPayload: response did not contain a text completion: {exc}"
                ) from exc
        if last_response is not None:
            raise ProviderHttpError(provider, model, last_response.status_code, last_response.text)
        raise RuntimeError(f"{provider} request failed without an HTTP response.")

    def _generate_from_provider(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        *,
        expect_json: bool,
        temperature: float,
        max_tokens: int,
        vision: bool = False,
        image_bytes: Optional[bytes] = None,
        mime_type: str = "image/jpeg",
        preserve_raw_json_on_parse_error: bool = False,
    ) -> str:
        if provider not in self.available:
            raise RuntimeError(f"Provider {provider} is not configured.")
        if provider in self.exhausted:
            raise RuntimeError(f"Provider {provider} is exhausted for this session.")
        kind = "vision" if vision else "text"
        initial_models = [
            model for model in self._models[provider][kind]
            if model not in self.dead_models[provider]
        ]
        if provider == "openrouter":
            initial_models = [model for model in initial_models if model.endswith(":free")]
        if not initial_models:
            raise RuntimeError(f"Provider {provider} has no configured usable {kind} model.")
        queue = list(initial_models)
        attempted: set[str] = set()
        discovery_attempted = False
        last_error: Optional[Exception] = None
        while queue:
            model = queue.pop(0)
            if model in attempted or model in self.dead_models[provider]:
                continue
            attempted.add(model)
            if provider == "openrouter" and not model.endswith(":free"):
                exc = ValueError("Every OpenRouter model ID must end with ':free'.")
                self._record_failure(provider, model, exc)
                raise exc
            try:
                text = self._request_provider(
                    provider,
                    model,
                    system_prompt,
                    user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    expect_json=expect_json,
                )
                if expect_json:
                    try:
                        text = json.dumps(self.extract_json_payload(text), ensure_ascii=False)
                    except ValueError:
                        if not preserve_raw_json_on_parse_error:
                            raise
                if text.strip():
                    self._promote_model(provider, model, vision=vision)
                return text
            except Exception as exc:
                last_error = exc
                self._record_failure(provider, model, exc)
                status_code = getattr(exc, "status_code", None)
                if status_code is None:
                    match = re.search(r"\bHTTP\s+(\d{3})\b", str(exc), flags=re.I)
                    status_code = int(match.group(1)) if match else None
                if status_code in (404, 410):
                    self.dead_models[provider].add(model)
                response_body = getattr(exc, "response_body", str(exc))
                if self._is_output_token_budget_limit(int(status_code or 0), response_body):
                    # Skip this provider for the oversized output call; never rotate its models
                    # under the identical token budget.
                    break
                if provider in self.exhausted:
                    break
                should_discover = status_code in (400, 404, 410) or (
                    provider == "openrouter" and status_code == 429
                )
                if should_discover and not discovery_attempted:
                    discovery_attempted = True
                    discovered = self._discover_provider_models(
                        provider,
                        vision=vision,
                        force_refresh=True,
                    )
                    candidates = [
                        candidate for candidate in discovered
                        if candidate not in attempted
                        and candidate not in queue
                        and candidate not in self.dead_models[provider]
                        and (provider != "openrouter" or candidate.endswith(":free"))
                    ]
                    if provider == "openrouter":
                        candidates = candidates[:4]
                    for candidate in reversed(candidates):
                        queue.insert(0, candidate)
        raise RuntimeError(str(last_error or f"No usable model for provider {provider}."))

    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        preferred_providers: Optional[list[str]] = None,
        expect_json: bool = False,
        temperature: float = 0.6,
        max_tokens: int = 4096,
        exclude_providers: Optional[Sequence[str]] = None,
        preserve_raw_json_on_parse_error: bool = False,
    ) -> tuple[str, str]:
        errors: list[str] = []
        excluded = set(exclude_providers or ())
        for provider in self._provider_order(preferred_providers, max_tokens=max_tokens):
            if provider in excluded or provider not in self.available or provider in self.exhausted:
                continue
            try:
                text = self._generate_from_provider(
                    provider,
                    system_prompt,
                    user_prompt,
                    expect_json=expect_json,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    preserve_raw_json_on_parse_error=preserve_raw_json_on_parse_error,
                )
                return text, provider
            except (RuntimeError, httpx.HTTPError) as exc:
                errors.append(f"{provider}: {exc}")
        detail = "; ".join(errors) if errors else "no configured providers are available"
        raise RuntimeError(f"All configured LLM providers failed: {detail}")

    def generate_tournament_drafts(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_competitors: int = 3,
    ) -> list[dict[str, str]]:
        if max_competitors < 1:
            raise ValueError("max_competitors must be at least 1")
        self.failure_diagnostics.clear()
        drafts: list[dict[str, str]] = []
        for provider in self._provider_order(None, max_tokens=7000):
            if len(drafts) >= max_competitors:
                break
            key_env = self.PROVIDERS[provider]["key_env"]
            if provider not in self.available:
                exc = RuntimeError(f"{key_env} is MISSING; provider is not configured.")
                self._record_failure(provider, "<not-configured>", exc)
                continue
            if provider in self.exhausted:
                exc = RuntimeError("Provider was already exhausted earlier in this session.")
                self._record_failure(provider, "<session-circuit-breaker>", exc)
                continue
            try:
                text = self._generate_from_provider(
                    provider,
                    system_prompt,
                    user_prompt,
                    expect_json=False,
                    temperature=0.72,
                    max_tokens=7000,
                )
                if text.strip():
                    drafts.append({"provider": provider, "text": text.strip()})
                    print(
                        f"[APEX LLM tournament] provider={provider} "
                        f"model={self.last_successful_models.get(provider, '<unknown>')} result=DRAFT",
                        flush=True,
                    )
                else:
                    self._record_failure(provider, self.last_successful_models.get(provider, "<unknown>"),
                        RuntimeError("EmptyModelDraft: provider returned an empty completion."))
            except Exception as exc:
                # _generate_from_provider has already logged every model attempt; this line retains
                # an explicit provider-level summary if it failed before a model could be attempted.
                if not any(item["provider"] == provider for item in self.failure_diagnostics):
                    self._record_failure(provider, "<provider>", exc)
        if not drafts:
            details = "\n".join(f" - {item['line']}" for item in self.failure_diagnostics)
            if not details:
                details = " - No configured LLM providers were available or no provider attempt completed."
            message = (
                "No configured free-tier tournament provider produced a draft."
                + chr(10) + "Per-provider failure diagnostics:" + chr(10) + details
            )
            raise RuntimeError(message)
        print(
            f"[APEX LLM tournament] produced={len(drafts)} requested={max_competitors} "
            f"providers={','.join(item['provider'] for item in drafts)}",
            flush=True,
        )
        return drafts

    def audit_image_grid(
        self,
        image_bytes: bytes,
        mime_type: str,
        shot_descriptions: list[str],
        visual_bible: VisualBible,
    ) -> list[DirectorCheckResult]:
        if not image_bytes:
            raise ValueError("image_bytes must not be empty")
        if not mime_type.startswith("image/"):
            raise ValueError("mime_type must be an image MIME type")
        if len(shot_descriptions) != 4:
            raise ValueError("audit_image_grid requires exactly four shot descriptions for a 2x2 contact sheet.")
        schema_hint = {
            "no_watermark_or_logo": "boolean",
            "no_deformed_anatomy_or_gibberish_text": "boolean",
            "matches_narration_and_mood": "boolean",
            "matches_visual_bible_palette": "boolean",
            "sharp_and_cinematic_framing": "boolean",
            "fix_instruction": "string; required when any boolean is false, at least 10 characters",
        }
        prompt = (
            "Inspect this single 2x2 storyboard contact sheet. Return ONLY a JSON array, one object per panel, "
            "in the same order as the shot descriptions. Apply strict visual QA; do not infer unseen details.\n"
            f"Shot descriptions: {json.dumps(shot_descriptions, ensure_ascii=False)}\n"
            f"Visual bible: {visual_bible.model_dump_json()}\nSchema: {json.dumps(schema_hint)}"
        )
        errors: list[str] = []
        for provider in self.VISION_ORDER:
            if provider not in self.available or provider in self.exhausted:
                continue
            try:
                raw = self._generate_from_provider(
                    provider,
                    "You are a strict documentary visual continuity director. Output JSON only.",
                    prompt,
                    expect_json=False,
                    temperature=0.0,
                    max_tokens=3000,
                    vision=True,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                )
                data = self.extract_json_payload(raw)
                if not isinstance(data, list) or len(data) != len(shot_descriptions):
                    raise ValueError(
                        "Vision QA response must be a JSON array with exactly one result per contact-sheet panel."
                    )
                return [DirectorCheckResult.model_validate(item) for item in data]
            except (RuntimeError, ValueError, TypeError) as exc:
                errors.append(f"{provider}: {exc}")
        raise RuntimeError(
            "All configured vision providers failed strict DirectorCheckResult validation: " + "; ".join(errors)
        )


def _run_probe() -> int:
    router = FreeTierLLMRouter(request_timeout=10.0)
    print("\nAPEX LLM live provider probe (10-second request timeout)")
    print(f"{'PROVIDER':<14} {'RESULT':<10} DETAILS")
    try:
        for provider in router.PROVIDER_ORDER:
            key_env = router.PROVIDERS[provider]["key_env"]
            if provider not in router.available:
                print(f"{provider:<14} {'SKIP':<10} {key_env}=MISSING")
                continue
            before = len(router.failure_diagnostics)
            try:
                router._generate_from_provider(
                    provider,
                    "You are a fast health probe. Reply with OK only.",
                    "Reply OK",
                    expect_json=False,
                    temperature=0.0,
                    max_tokens=12,
                )
                model = router.last_successful_models.get(provider, "<unknown>")
                print(f"{provider:<14} {'OK':<10} {model}")
            except Exception as exc:
                new_items = router.failure_diagnostics[before:]
                if new_items:
                    last = new_items[-1]
                    reason = f"{last['status']} {last['snippet']}"
                else:
                    reason = f"{type(exc).__name__}: {FreeTierLLMRouter._safe_snippet(exc)}"
                print(f"{provider:<14} {'FAIL':<10} {reason}")
    finally:
        router.close()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="APEX dynamic free-tier LLM router diagnostics.")
    parser.add_argument("--probe", action="store_true", help="Probe every configured provider with a tiny Reply OK call.")
    args = parser.parse_args(argv)
    if not args.probe:
        parser.print_help()
        return 0
    return _run_probe()


if __name__ == "__main__":
    raise SystemExit(main())
