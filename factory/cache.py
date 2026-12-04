"""Content-addressed caches for provider responses and reusable API searches."""

import hashlib
import json
import os
import time
from pathlib import Path


CACHE_TTL_SECONDS = 86400


def _key(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _provider_cache_file(provider, model, system_prompt, user_prompt, parameters=None, cache_dir=None):
    directory = Path(
        cache_dir
        or os.environ.get("SWC_CACHE_DIR", Path(__file__).resolve().parent / "cache")
    ) / "llm"
    return directory / (_key({
        "provider": provider,
        "model": model,
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "parameters": parameters or {},
    }) + ".json")


def invalidate_provider_cache(provider, model, system_prompt, user_prompt, parameters=None, cache_dir=None):
    cache_file = _provider_cache_file(
        provider, model, system_prompt, user_prompt, parameters=parameters, cache_dir=cache_dir
    )
    try:
        cache_file.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


def cached_provider_text(
    provider,
    model,
    system_prompt,
    user_prompt,
    producer,
    parameters=None,
    cache_dir=None,
    validator=None,
):
    """Return a cached LLM text response or call and cache the provider."""
    if os.environ.get("SWC_CACHE_LLM", "1").lower() in {"0", "false", "no"}:
        return producer()

    cache_file = _provider_cache_file(
        provider, model, system_prompt, user_prompt, parameters=parameters, cache_dir=cache_dir
    )

    if cache_file.is_file():
        try:
            with cache_file.open("r", encoding="utf-8") as stream:
                record = json.load(stream)
            if not isinstance(record, dict) or not isinstance(record.get("text"), str):
                print(f"WARN: ignoring malformed LLM cache file {cache_file}")
            else:
                text = record["text"]
                created_at = record.get("created_at")
                age = time.time() - created_at if isinstance(
                    created_at, (int, float)
                ) and not isinstance(created_at, bool) else CACHE_TTL_SECONDS + 1
                if 0 <= age <= CACHE_TTL_SECONDS and (
                    validator is None or validator(text)
                ):
                    print(f"   CACHE HIT: {provider}/{model}")
                    return text
                if age > CACHE_TTL_SECONDS:
                    print(f"WARN: ignoring expired LLM cache {cache_file}")
                else:
                    print(f"WARN: discarding invalid cached LLM response {cache_file}")
                try:
                    cache_file.unlink()
                except OSError as e:
                    print(f"[cache] cleanup failed (non-fatal): {e}")
                if age <= CACHE_TTL_SECONDS:
                    return producer()
        except (OSError, json.JSONDecodeError, UnicodeError, TypeError, ValueError) as exc:
            print(f"WARN: could not read LLM cache {cache_file}: {exc}")

    text = producer()
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{provider}/{model} returned empty text")
    if validator is not None and not validator(text):
        print(f"WARN: refusing to cache invalid LLM response for {provider}/{model}")
        return text
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_file.with_name(cache_file.name + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(
                {"created_at": time.time(), "text": text},
                stream,
                ensure_ascii=False,
            )
            stream.write("\n")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise OSError(f"LLM cache write was empty: {temporary}")
        temporary.replace(cache_file)
    except OSError as exc:
        print(f"WARN: could not persist LLM cache: {exc}")
    return text


def cached_query_json(provider, query, producer, cache_dir=None, ttl_seconds=86400):
    """Cache successful non-empty provider search results for a bounded TTL."""
    directory = Path(
        cache_dir
        or os.environ.get("SWC_CACHE_DIR", Path(__file__).resolve().parent / "cache")
    ) / "queries"
    cache_file = directory / (_key({"provider": provider, "query": query}) + ".json")

    if cache_file.is_file():
        try:
            with cache_file.open("r", encoding="utf-8") as stream:
                record = json.load(stream)
            if (
                isinstance(record, dict)
                and time.time() - float(record.get("created_at", 0)) <= ttl_seconds
                and isinstance(record.get("results"), list)
                and record["results"]
            ):
                print(f"   CACHE HIT: {provider} query")
                return record["results"]
        except (OSError, json.JSONDecodeError, UnicodeError, TypeError, ValueError) as exc:
            print(f"WARN: ignoring invalid query cache {cache_file}: {exc}")

    results = producer()
    if not isinstance(results, list):
        raise TypeError(f"{provider} search result must be a list")
    if results:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            temporary = cache_file.with_name(cache_file.name + ".tmp")
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(
                    {"created_at": time.time(), "results": results},
                    stream,
                    ensure_ascii=False,
                )
                stream.write("\n")
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise OSError(f"Query cache write was empty: {temporary}")
            temporary.replace(cache_file)
        except OSError as exc:
            print(f"WARN: could not persist {provider} query cache: {exc}")
    return results
