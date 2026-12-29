from __future__ import annotations

import base64
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

import httpx

from apex.core.schema import DirectorCheckResult, VisualBible
from apex.core.secrets_registry import get_available_providers


class FreeTierLLMRouter:
    """Synchronous HTTP router with per-provider pacing and session failover."""
    PROVIDERS: dict[str, dict[str, Any]] = {
        "gemini": {"endpoint": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", "key_env": "GEMINI_API_KEY", "text": ["gemini-2.5-flash", "gemini-2.0-flash"], "vision": ["gemini-2.5-flash", "gemini-2.0-flash"], "interval": 1.5, "family": "gemini"},
        "groq": {"endpoint": "https://api.groq.com/openai/v1/chat/completions", "key_env": "GROQ_API_KEY", "text": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"], "vision": ["meta-llama/llama-4-scout-17b-16e-instruct"], "interval": 1.5},
        "sambanova": {"endpoint": "https://api.sambanova.ai/v1/chat/completions", "key_env": "SAMBANOVA_API_KEY", "text": ["Meta-Llama-3.3-70B-Instruct"], "vision": ["Llama-3.2-11B-Vision-Instruct"], "interval": 1.5},
        "openrouter": {"endpoint": "https://openrouter.ai/api/v1/chat/completions", "key_env": "OPENROUTER_API_KEY", "text": ["deepseek/deepseek-r1-0528:free", "meta-llama/llama-3.3-70b-instruct:free", "qwen/qwen3-235b-a22b:free"], "vision": ["qwen/qwen2.5-vl-72b-instruct:free"], "interval": 1.5},
        "mistral": {"endpoint": "https://api.mistral.ai/v1/chat/completions", "key_env": "MISTRAL_API_KEY", "text": ["mistral-small-latest"], "vision": [], "interval": 1.5},
        "deepseek": {"endpoint": "https://api.deepseek.com/chat/completions", "key_env": "DEEPSEEK_API_KEY", "text": ["deepseek-chat"], "vision": [], "interval": 1.5},
        "nvidia_nim": {"endpoint": "https://integrate.api.nvidia.com/v1/chat/completions", "key_env": "NVIDIA_API_KEY", "text": ["meta/llama-3.3-70b-instruct"], "vision": [], "interval": 1.5},
        "krutrim": {"endpoint": "https://cloud.olakrutrim.com/v1/chat/completions", "key_env": "KRUTRIM_API_KEY", "text": ["Krutrim-spectre-v2"], "vision": [], "interval": 1.5},
    }
    PROVIDER_ORDER = ("gemini", "groq", "sambanova", "openrouter", "mistral", "deepseek", "nvidia_nim", "krutrim")
    TOURNAMENT_ORDER = ("gemini", "groq", "sambanova", "openrouter")
    VISION_ORDER = ("gemini", "groq", "sambanova")

    def __init__(self, http_client: Optional[httpx.Client] = None, *, env: Optional[Mapping[str, str]] = None,
                 min_interval_sec: Optional[float] = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 model_overrides: Optional[Mapping[str, Sequence[str] | str]] = None,
                 dynamic_gemini_discovery: bool = False, cache_dir: Optional[Path] = None) -> None:
        self.http = http_client or httpx.Client(timeout=httpx.Timeout(45.0, connect=10.0))
        self._owns_client = http_client is None
        self.env = dict(os.environ if env is None else env)
        self.min_interval_sec, self.clock, self.sleep = min_interval_sec, clock, sleep
        self.cache_dir = Path(cache_dir) if cache_dir is not None else Path.cwd() / ".apex_cache"
        self.exhausted: set[str] = set()
        self._token_balance: dict[str, float] = {provider: 1.0 for provider in self.PROVIDERS}
        self._token_updated: dict[str, float] = {}
        self._models = {p: {"text": list(d["text"]), "vision": list(d["vision"])} for p, d in self.PROVIDERS.items()}
        for provider, models in (model_overrides or {}).items():
            if provider not in self.PROVIDERS:
                raise ValueError(f"Unsupported provider: {provider}")
            values = [models] if isinstance(models, str) else list(models)
            if provider == "openrouter" and any(not str(model).endswith(":free") for model in values):
                raise ValueError("Every OpenRouter model ID must end with ':free'.")
            self._models[provider]["text"] = [str(model) for model in values]
        if any(not model.endswith(":free") for model in self._models["openrouter"]["text"] + self._models["openrouter"]["vision"]):
            raise ValueError("Every OpenRouter model ID must end with ':free'.")
        self.available = set(get_available_providers("llm", env=self.env))
        if dynamic_gemini_discovery and "gemini" in self.available:
            self._discover_gemini_models()

    def close(self) -> None:
        if self._owns_client:
            self.http.close()

    def _api_key(self, provider: str) -> str:
        value = self.env.get(self.PROVIDERS[provider]["key_env"], "").strip()
        if not value:
            raise RuntimeError(f"Provider {provider} is not configured: {self.PROVIDERS[provider]['key_env']} is missing.")
        return value

    def _paced(self, provider: str) -> None:
        interval = self.min_interval_sec
        if interval is None:
            interval = float(self.PROVIDERS[provider].get("interval", 1.5))
        if interval <= 0:
            return
        now = self.clock()
        updated = self._token_updated.get(provider, now)
        tokens = min(1.0, self._token_balance.get(provider, 1.0) + max(0.0, now - updated) / interval)
        if tokens < 1.0:
            self.sleep((1.0 - tokens) * interval)
            now = self.clock()
            tokens = min(1.0, tokens + max(0.0, now - updated) / interval)
        self._token_balance[provider] = max(0.0, tokens - 1.0)
        self._token_updated[provider] = now

    def _provider_order(self, preferred: Optional[Sequence[str]]) -> list[str]:
        if preferred is None:
            return list(self.PROVIDER_ORDER)
        invalid = [p for p in preferred if p not in self.PROVIDERS]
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

    def _discover_gemini_models(self) -> None:
        cache_file, now = self.cache_dir / "models_cache.json", time.time()
        try:
            if cache_file.exists():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                models = cached.get("models")
                if cached.get("saved_at", 0) > now - 86400 and isinstance(models, list):
                    filtered = [m for m in models if isinstance(m, str) and "generateContent" in m]
                    if filtered:
                        self._models["gemini"]["text"] = [m.rsplit("/", 1)[-1] for m in filtered]
                        self._models["gemini"]["vision"] = list(self._models["gemini"]["text"])
                        return
        except (OSError, ValueError, TypeError):
            pass
        try:
            response = self.http.get("https://generativelanguage.googleapis.com/v1beta/models",
                                     headers={"x-goog-api-key": self._api_key("gemini"), "User-Agent": "APEX-Studio-Engine/2.0"})
            if response.status_code == 200:
                raw = response.json().get("models", [])
                names = [str(item.get("name", "")).rsplit("/", 1)[-1] for item in raw
                         if "generateContent" in item.get("supportedGenerationMethods", [])]
                if names:
                    self._models["gemini"]["text"] = names[:12]
                    self._models["gemini"]["vision"] = list(names[:12])
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    temporary = cache_file.with_suffix(".tmp")
                    temporary.write_text(json.dumps({"saved_at": now, "models": [f"models/{n}" for n in names[:12]]}), encoding="utf-8")
                    temporary.replace(cache_file)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            return

    def _messages(self, system_prompt: str, user_prompt: str, image_data: Optional[str] = None) -> list[dict[str, Any]]:
        content: Any = user_prompt
        if image_data:
            content = [{"type": "text", "text": user_prompt}, {"type": "image_url", "image_url": {"url": image_data}}]
        return [{"role": "system", "content": system_prompt}, {"role": "user", "content": content}]

    def _request_provider(self, provider: str, model: str, system_prompt: str, user_prompt: str, *,
                          temperature: float, max_tokens: int, image_bytes: Optional[bytes] = None,
                          mime_type: str = "image/jpeg") -> str:
        if provider == "openrouter" and not model.endswith(":free"):
            raise ValueError("Every OpenRouter model ID must end with ':free'.")
        api_key = self._api_key(provider)
        self._paced(provider)
        definition = self.PROVIDERS[provider]
        if definition.get("family") == "gemini":
            url = definition["endpoint"].format(model=model)
            parts = [{"text": user_prompt}]
            if image_bytes is not None:
                parts.append({"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}})
            payload = {"systemInstruction": {"parts": [{"text": system_prompt}]},
                       "contents": [{"role": "user", "parts": parts}],
                       "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
            headers = {"x-goog-api-key": api_key, "Content-Type": "application/json", "User-Agent": "APEX-Studio-Engine/2.0"}
        else:
            url = definition["endpoint"]
            image_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}" if image_bytes is not None else None
            payload = {"model": model, "messages": self._messages(system_prompt, user_prompt, image_url),
                       "temperature": temperature, "max_tokens": max_tokens}
            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": "APEX-Studio-Engine/2.0"}
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://github.com/arungrowth11-blip/swc-documentary-factory"
                headers["X-Title"] = "APEX Studio Engine"
        last_error: Optional[Exception] = None
        for attempt in range(3):
            try:
                response = self.http.post(url, headers=headers, json=payload)
            except httpx.RequestError as exc:
                last_error = exc
                break
            if response.status_code in (401, 402, 403):
                self.exhausted.add(provider)
                raise RuntimeError(f"Provider {provider} exhausted for this session (HTTP {response.status_code}).")
            if response.status_code in (429, 503):
                last_error = RuntimeError(f"Provider {provider} returned HTTP {response.status_code}.")
                if attempt < 2:
                    self.sleep(min(2 ** attempt, 4))
                    continue
                break
            if response.status_code >= 400:
                raise RuntimeError(f"Provider {provider} returned HTTP {response.status_code}: {response.text[:300]}")
            try:
                data = response.json()
                if definition.get("family") == "gemini":
                    return str(data["candidates"][0]["content"]["parts"][0]["text"])
                return str(data["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise RuntimeError(f"Provider {provider} returned an invalid response payload.") from exc
        if last_error:
            raise RuntimeError(f"Provider {provider} request failed: {last_error}") from last_error
        raise RuntimeError(f"Provider {provider} request failed without a response.")

    def _generate_from_provider(self, provider: str, system_prompt: str, user_prompt: str, *,
                                expect_json: bool, temperature: float, max_tokens: int,
                                vision: bool = False, image_bytes: Optional[bytes] = None,
                                mime_type: str = "image/jpeg") -> str:
        if provider not in self.available:
            raise RuntimeError(f"Provider {provider} is not configured.")
        if provider in self.exhausted:
            raise RuntimeError(f"Provider {provider} is exhausted for this session.")
        models = self._models[provider]["vision" if vision else "text"]
        if not models:
            raise RuntimeError(f"Provider {provider} has no configured {'vision' if vision else 'text'} model.")
        last_error: Optional[Exception] = None
        for model in models:
            if provider == "openrouter" and not model.endswith(":free"):
                raise ValueError("Every OpenRouter model ID must end with ':free'.")
            try:
                text = self._request_provider(provider, model, system_prompt, user_prompt,
                    temperature=temperature, max_tokens=max_tokens, image_bytes=image_bytes, mime_type=mime_type)
                if expect_json:
                    return json.dumps(self.extract_json_payload(text), ensure_ascii=False)
                return text
            except RuntimeError as exc:
                last_error = exc
                if provider in self.exhausted:
                    break
        raise RuntimeError(str(last_error or f"No usable model for provider {provider}."))

    def generate_text(self, system_prompt: str, user_prompt: str, *,
                      preferred_providers: Optional[list[str]] = None, expect_json: bool = False,
                      temperature: float = 0.6, max_tokens: int = 4096) -> tuple[str, str]:
        errors: list[str] = []
        for provider in self._provider_order(preferred_providers):
            if provider not in self.available or provider in self.exhausted:
                continue
            try:
                text = self._generate_from_provider(provider, system_prompt, user_prompt,
                    expect_json=expect_json, temperature=temperature, max_tokens=max_tokens)
                return text, provider
            except (RuntimeError, httpx.HTTPError) as exc:
                errors.append(f"{provider}: {exc}")
        detail = "; ".join(errors) if errors else "no configured providers are available"
        raise RuntimeError(f"All configured LLM providers failed: {detail}")

    def generate_tournament_drafts(self, system_prompt: str, user_prompt: str, *,
                                  max_competitors: int = 3) -> list[dict[str, str]]:
        if max_competitors < 1:
            raise ValueError("max_competitors must be at least 1")
        drafts: list[dict[str, str]] = []
        for provider in self.TOURNAMENT_ORDER:
            if len(drafts) >= max_competitors:
                break
            if provider not in self.available or provider in self.exhausted:
                continue
            try:
                text = self._generate_from_provider(provider, system_prompt, user_prompt,
                    expect_json=False, temperature=0.72, max_tokens=7000)
                if text.strip():
                    drafts.append({"provider": provider, "text": text.strip()})
            except RuntimeError:
                continue
        if not drafts:
            raise RuntimeError("No configured free-tier tournament provider produced a draft.")
        return drafts

    def audit_image_grid(self, image_bytes: bytes, mime_type: str, shot_descriptions: list[str],
                         visual_bible: VisualBible) -> list[DirectorCheckResult]:
        if not image_bytes:
            raise ValueError("image_bytes must not be empty")
        if not mime_type.startswith("image/"):
            raise ValueError("mime_type must be an image MIME type")
        if len(shot_descriptions) != 4:
            raise ValueError("audit_image_grid requires exactly four shot descriptions for a 2x2 contact sheet.")
        schema_hint = {"no_watermark_or_logo": "boolean", "no_deformed_anatomy_or_gibberish_text": "boolean",
            "matches_narration_and_mood": "boolean", "matches_visual_bible_palette": "boolean",
            "sharp_and_cinematic_framing": "boolean",
            "fix_instruction": "string; required when any boolean is false, at least 10 characters"}
        prompt = ("Inspect this single 2x2 storyboard contact sheet. Return ONLY a JSON array, one object per panel, "
            "in the same order as the shot descriptions. Apply strict visual QA; do not infer unseen details.\n"
            f"Shot descriptions: {json.dumps(shot_descriptions, ensure_ascii=False)}\n"
            f"Visual bible: {visual_bible.model_dump_json()}\nSchema: {json.dumps(schema_hint)}")
        errors: list[str] = []
        for provider in self.VISION_ORDER:
            if provider not in self.available or provider in self.exhausted:
                continue
            try:
                raw = self._generate_from_provider(provider, "You are a strict documentary visual continuity director. Output JSON only.",
                    prompt, expect_json=False, temperature=0.0, max_tokens=3000,
                    vision=True, image_bytes=image_bytes, mime_type=mime_type)
                data = self.extract_json_payload(raw)
                if not isinstance(data, list) or len(data) != len(shot_descriptions):
                    raise ValueError("Vision QA response must be a JSON array with exactly one result per contact-sheet panel.")
                return [DirectorCheckResult.model_validate(item) for item in data]
            except (RuntimeError, ValueError, TypeError) as exc:
                errors.append(f"{provider}: {exc}")
        raise RuntimeError("All configured vision providers failed strict DirectorCheckResult validation: " + "; ".join(errors))
