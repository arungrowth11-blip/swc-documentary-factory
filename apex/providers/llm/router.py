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
            "text": ["gemini-2.5-flash", "gemini-2.0-flash"],
            "vision": ["gemini-2.5-flash", "gemini-2.0-flash"],
            "interval": 1.5,
            "family": "gemini",
        },
        "groq": {
            "endpoint": "https://api.groq.com/openai/v1/chat/completions",
            "key_env": "GROQ_API_KEY",
            "text": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
            "vision": ["meta-llama/llama-4-scout-17b-16e-instruct"],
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
        "gemini", "groq", "sambanova", "openrouter",
        "mistral", "nvidia_nim", "deepseek", "krutrim",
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
        value = self.env.get(self.PROVIDERS[provider]["key_env"], "").strip()
        if not value:
            raise RuntimeError(
                f"Provider {provider} is not configured: {self.PROVIDERS[provider]['key_env']} is missing."
            )
        return value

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

    def _provider_order(self, preferred: Optional[Sequence[str]]) -> list[str]:
        if preferred is None:
            return list(self.PROVIDER_ORDER)
        invalid = [provider for provider in preferred if provider not in self.PROVIDERS]
        if invalid:
            raise ValueError(f"Unknown LLM provider(s): {', '.join(invalid)}")
        return list(dict.fromkeys(list(preferred) + [p for p in self.PROVIDER_ORDER if p not in preferred]))

    @staticmethod
    def extract_json_payload(raw_text: str) -> dict[str, Any] | list[Any]:
        """Extract the first valid JSON object or array from a model response."""
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("Model response does not contain JSON text.")
        cleaned = raw_text.strip().lstrip("\ufeff")
        cleaned = re.sub(r"^\x60{3}(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*\x60{3}$", "", cleaned)
        decoder = json.JSONDecoder()
        for index, char in enumerate(cleaned):
            if char not in "[{":
                continue
            try:
                payload, _ = decoder.raw_decode(cleaned[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(payload, (dict, list)):
                return payload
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
                if not re.search(r"(?:flash|pro)", model_id, flags=re.I):
                    continue
            elif provider == "groq":
                lower = model_id.casefold()
                if any(term in lower for term in ("whisper", "guard", "tts", "distil", "audio")):
                    continue
                if not re.search(r"(?:llama-3\.3|llama-3\.1|qwen|gpt-oss)", lower):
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
            if vision:
                modalities = item.get("architecture", {}).get("modality") if isinstance(item.get("architecture"), Mapping) else ""
                if provider != "gemini" and not any(
                    marker in str(modalities).casefold() for marker in ("image", "vision")
                ):
                    continue
            if model_id not in selected:
                selected.append(model_id)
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

    def _discover_provider_models(self, provider: str, *, vision: bool = False) -> list[str]:
        """Discover current chat-capable models, cached per provider for 24 hours."""
        cached = self._read_discovery_cache(provider, vision=vision)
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
            discovered = self._filter_discovered_models(provider, items, vision=vision)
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
            self._models[provider]["vision" if vision else "text"] = discovered
            if provider == "gemini":
                self._models[provider]["text"] = list(current_text or discovered)
                self._models[provider]["vision"] = list(current_vision or discovered)
            return discovered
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
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            }
            headers = {
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
                "User-Agent": "APEX-Studio-Engine/2.1",
            }
        else:
            url = definition["endpoint"]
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
            if response.status_code in (401, 402, 403):
                self.exhausted.add(provider)
                raise ProviderHttpError(provider, model, response.status_code, response.text)
            if response.status_code in (429, 503):
                if attempt < 2:
                    self.sleep(min(2 ** attempt, 4))
                    continue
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
    ) -> str:
        if provider not in self.available:
            raise RuntimeError(f"Provider {provider} is not configured.")
        if provider in self.exhausted:
            raise RuntimeError(f"Provider {provider} is exhausted for this session.")
        kind = "vision" if vision else "text"
        initial_models = list(self._models[provider][kind])
        if not initial_models:
            raise RuntimeError(f"Provider {provider} has no configured {kind} model.")
        queue = list(initial_models)
        attempted: set[str] = set()
        discovery_attempted = False
        last_error: Optional[Exception] = None
        while queue:
            model = queue.pop(0)
            if model in attempted:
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
                )
                if expect_json:
                    text = json.dumps(self.extract_json_payload(text), ensure_ascii=False)
                if text.strip():
                    self.last_successful_models[provider] = model
                return text
            except Exception as exc:
                last_error = exc
                self._record_failure(provider, model, exc)
                status_code = getattr(exc, "status_code", None)
                if status_code is None:
                    match = re.search(r"\bHTTP\s+(\d{3})\b", str(exc), flags=re.I)
                    status_code = int(match.group(1)) if match else None
                if provider in self.exhausted:
                    break
                if status_code in (400, 404) and not discovery_attempted:
                    discovery_attempted = True
                    discovered = self._discover_provider_models(provider, vision=vision)
                    for new_model in reversed(discovered):
                        if new_model not in attempted and new_model not in queue:
                            queue.insert(0, new_model)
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
    ) -> tuple[str, str]:
        errors: list[str] = []
        for provider in self._provider_order(preferred_providers):
            if provider not in self.available or provider in self.exhausted:
                continue
            try:
                text = self._generate_from_provider(
                    provider,
                    system_prompt,
                    user_prompt,
                    expect_json=expect_json,
                    temperature=temperature,
                    max_tokens=max_tokens,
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
        for provider in self.TOURNAMENT_ORDER:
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
