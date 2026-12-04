"""Local, dependency-light helpers for SWC Factory operations."""

import copy
import ctypes
import importlib.util
import json
import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml


_USAGE_LOCK = threading.Lock()
_QUICK_SKIPPED_FLAGS = {"check_color_consistency"}


def prepare_topic(topic: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize topic length and offer bounded title ideas without changing facts."""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("Topic must be non-empty text")
    normalized = " ".join(topic.split())
    words = normalized.split()
    if len(words) < 3:
        expanded = f"How does {normalized} work?"
        return {"topic": expanded, "suggestions": [expanded], "changed": True}
    if len(words) > 8:
        root = " ".join(words[:8])
        subject = re.sub(r"^(?:how|why|what)\s+", "", root, flags=re.I)
        return {"topic": normalized, "suggestions": [
            f"How {subject} works", f"Why {subject} matters",
            f"What {subject} changes"], "changed": False}
    return {"topic": normalized, "suggestions": [], "changed": normalized != topic}


def apply_safe_fallback(rule_name: str, package: dict[str, Any],
                        topic: str = "") -> dict[str, Any]:
    """Called by script generation for audited fallbacks; placeholders never pass release checks."""
    if not isinstance(package, dict):
        raise TypeError("Package must be a mapping")
    result = copy.deepcopy(package)
    actions = result.setdefault("fallback_actions", [])
    if not isinstance(actions, list):
        raise ValueError("fallback_actions must be a list")
    if rule_name == "source_cards":
        shots = result.setdefault("shotlist", [])
        if not isinstance(shots, list):
            raise ValueError("shotlist must be a list")
        if not any(isinstance(shot, dict) and shot.get("graphic_type") == "source_card"
                   for shot in shots):
            shots.append({
                "shot_id": "UNVERIFIED_SOURCE_PLACEHOLDER",
                "graphic_type": "source_card",
                "source_card": {"source_id": "", "claim": "UNVERIFIED - REPLACE BEFORE RELEASE",
                                "source": "UNVERIFIED PLACEHOLDER", "date": "",
                                "source_tier": ""},
                "release_blocking_placeholder": True,
            })
            actions.append("Added an explicitly unverified source-card placeholder; release remains blocked.")
    elif rule_name == "title_thumbnail":
        title = " ".join(topic.split())
        if not title:
            raise ValueError("A configured topic is required for a safe title fallback")
        result["titles"] = [title]
        result.setdefault("thumbnail", {})["text_overlay"] = title[:60]
        actions.append("Replaced invalid title/overlay with the configured topic; revalidation is required.")
    elif rule_name == "climax_silence":
        result.setdefault("validation_notes", []).append(
            "Climax silence placement requires a rendered-media check; no silence was fabricated.")
        actions.append("Recorded a required climax-silence check; release remains blocked until verified.")
    else:
        raise ValueError(f"Unsupported safe fallback: {rule_name}")
    return result


def estimate_video_length(script_text: str, minimum_minutes: float = 8,
                          maximum_minutes: float = 13) -> dict[str, Any]:
    """Reserved for editor planning; not used as a pipeline compliance gate."""
    if not isinstance(script_text, str):
        raise TypeError("Script must be text")
    if minimum_minutes <= 0 or maximum_minutes <= minimum_minutes:
        raise ValueError("Video-length bounds must be positive and ordered")
    count = len(re.findall(r"\b[\w'-]+\b", script_text))
    minutes = count / 142 + 0.5
    warnings = []
    if minutes < minimum_minutes:
        warnings.append(f"Estimated duration {minutes:.1f} min is below {minimum_minutes:g} min")
    if minutes > maximum_minutes:
        warnings.append(f"Estimated duration {minutes:.1f} min exceeds {maximum_minutes:g} min")
    return {"word_count": count, "minutes": round(minutes, 2), "warnings": warnings}


def track_api_call(provider: str, endpoint: str, metrics_dir: str | Path,
                   daily_limits: dict[str, int] | None = None,
                   now: datetime | None = None) -> dict[str, Any]:
    """Called by instrumented provider clients to atomically count real request attempts."""
    if not provider.strip() or not endpoint.strip():
        raise ValueError("Provider and endpoint are required")
    timestamp = now or datetime.now()
    root = Path(metrics_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"api_usage_{timestamp:%Y-%m}.json"
    with _USAGE_LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"API usage metrics file is unreadable: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("API usage metrics root must be an object")
        days = data.setdefault("days", {})
        day = days.setdefault(timestamp.strftime("%Y-%m-%d"), {})
        record = day.setdefault(provider.casefold(), {"calls": 0, "endpoints": {}})
        if not isinstance(record, dict) or not isinstance(record.get("calls", 0), int):
            raise ValueError("Provider usage record is malformed")
        record["calls"] = record.get("calls", 0) + 1
        endpoints = record.setdefault("endpoints", {})
        endpoints[endpoint] = endpoints.get(endpoint, 0) + 1
        temporary = path.with_suffix(".json.partial")
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(path)
    limit = (daily_limits or {}).get(provider.casefold())
    calls = record["calls"]
    return {"provider": provider.casefold(), "calls_today": calls, "daily_limit": limit,
            "warning": bool(limit and calls >= limit * 0.8), "path": str(path)}


def auto_recover(stage_output: str | dict[str, Any],
                 config: dict[str, Any] | None = None) -> str | dict[str, Any]:
    """Called by v13.py:_run_stage for bounded title recovery; all edits stay auditable."""
    if isinstance(stage_output, str):
        lines = stage_output.lstrip("\ufeff").splitlines()
        while lines and re.match(r"^\s*(?:script|narration|hook)\s*:\s*$", lines[0], re.I):
            lines.pop(0)
        return "\n".join(lines).strip()
    if not isinstance(stage_output, dict):
        raise TypeError("Stage output must be text or a package mapping")
    result = copy.deepcopy(stage_output)
    titles = result.get("titles", [])
    topic = (config or {}).get("video", {}).get("topic", "")
    if isinstance(titles, list) and topic and any(
            not isinstance(title, str) or len(title) < 12 or "shotlist" in title.casefold()
            or "{" in title for title in titles):
        result["titles"] = [topic]
        result.setdefault("auto_recovery", []).append(
            "Replaced malformed title with configured topic; title-thumbnail validation is required.")
    return result


def load_topic_queue(path: str | Path) -> dict[str, Any]:
    """Load and validate an ordered YAML queue without advancing its cursor."""
    queue_path = Path(path)
    try:
        data = yaml.safe_load(queue_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Could not read topic queue {queue_path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("topics"), list):
        raise ValueError("Topic queue must contain a topics list")
    for index, item in enumerate(data["topics"]):
        if not isinstance(item, dict) or not isinstance(item.get("topic"), str) or not item["topic"].strip():
            raise ValueError(f"Queue topic {index + 1} must contain non-empty topic text")
    cursor = data.get("next_index", 0)
    if not isinstance(cursor, int) or isinstance(cursor, bool) or not 0 <= cursor <= len(data["topics"]):
        raise ValueError("Topic queue next_index is outside the queue")
    return data


def advance_topic_queue(path: str | Path, expected_topic: str) -> dict[str, Any]:
    """Advance the queue only after successful processing of its current topic."""
    queue_path = Path(path)
    data = load_topic_queue(queue_path)
    index = data["next_index"]
    if index >= len(data["topics"]) or data["topics"][index]["topic"] != expected_topic:
        raise ValueError("Queue cursor does not match the successfully processed topic")
    data["next_index"] = index + 1
    temporary = queue_path.with_suffix(queue_path.suffix + ".partial")
    temporary.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    temporary.replace(queue_path)
    return data


def low_memory_settings(config: dict[str, Any]) -> dict[str, int | bool]:
    """Return bounded 4-GB-friendly media settings without lowering compliance gates."""
    capabilities = config.get("capabilities", {}) if isinstance(config, dict) else {}
    enabled = bool(capabilities.get("low_memory_mode", False))
    hardware = config.get("hardware", {}) if isinstance(config, dict) else {}
    return {
        "enabled": enabled,
        "cpu_threads": min(2, int(hardware.get("cpu_threads", 2))) if enabled else int(hardware.get("cpu_threads", 0)),
        "frame_cache_seconds": min(30, int(hardware.get("frame_cache_seconds", 30))) if enabled else int(hardware.get("frame_cache_seconds", 0)),
        "max_parallel_downloads": min(2, int(hardware.get("max_parallel_downloads", 2))) if enabled else int(hardware.get("max_parallel_downloads", 0)),
    }


def doctor_checks(config: dict[str, Any], required_modules: tuple[str, ...] = ()) -> list[dict[str, str]]:
    """Report local paths, free disk, memory, modules, and config without network calls."""
    results = []
    for label, value in config.get("paths", {}).items():
        if label.endswith("_dir") or label in {"env_file"}:
            path = Path(value)
            present = path.is_file() if label == "env_file" else path.is_dir()
            creatable = label in {"logs_dir", "cache_dir", "metrics_dir", "vault_index_dir"}
            results.append({"check": f"path:{label}", "status": "pass" if present else "fail",
                            "detail": str(path) if present else f"Missing: {path}"})
            if not present and creatable:
                results[-1]["status"] = "warn"
                results[-1]["detail"] = f"Will be created as needed: {path}"
    working = Path(config.get("paths", {}).get("working_dir", "."))
    try:
        free_gb = shutil.disk_usage(working).free / (1024 ** 3)
        minimum = float(config.get("resource_guards", {}).get("minimum_free_disk_gb", 0))
        results.append({"check": "disk", "status": "pass" if free_gb >= minimum else "fail",
                        "detail": f"{free_gb:.1f} GiB free; {minimum:.1f} GiB required"})
    except OSError as exc:
        results.append({"check": "disk", "status": "fail", "detail": str(exc)})
    for module in required_modules:
        present = importlib.util.find_spec(module) is not None
        results.append({"check": f"module:{module}", "status": "pass" if present else "fail",
                        "detail": "installed" if present else "not installed"})
    if os.name == "nt":
        memory_kb = ctypes.c_ulonglong()
        available = ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(
            ctypes.byref(memory_kb))
        if available:
            ram_gb = memory_kb.value / (1024 ** 2)
            status = "pass" if ram_gb >= 4 else "warn"
            results.append({"check": "ram", "status": status,
                            "detail": f"{ram_gb:.1f} GiB installed; low-memory mode is recommended below 4 GiB"})
        else:
            results.append({"check": "ram", "status": "skipped",
                            "detail": "Windows could not report installed memory"})
    else:
        results.append({"check": "ram", "status": "skipped",
                        "detail": "Installed-RAM check is currently Windows-specific"})
    results.append({"check": "api_reachability", "status": "skipped",
                    "detail": "Doctor mode makes no network requests"})
    return results


def apply_quick_mode(validation: dict[str, Any], enabled: bool) -> dict[str, Any]:
    """Disable only explicitly optional expensive checks; preserve release gates."""
    if not isinstance(validation, dict):
        raise TypeError("Validation settings must be a mapping")
    result = dict(validation)
    skipped = []
    if enabled:
        for flag in _QUICK_SKIPPED_FLAGS:
            if result.get(flag, False):
                result[flag] = False
                skipped.append(flag)
    result["_quick_mode_skipped_checks"] = skipped
    return result


def log_api_call_from_env(provider: str, endpoint: str) -> dict[str, Any]:
    """Record one real request using metrics settings exported by the factory."""
    if os.environ.get("SWC_COST_TRACKING", "1").strip() == "0":
        return {"tracked": False, "warning": False}
    metrics_dir = os.environ.get("SWC_METRICS_DIR")
    if not metrics_dir:
        return {"tracked": False, "warning": False}
    limits_raw = os.environ.get("SWC_API_DAILY_LIMITS", "{}")
    try:
        limits = json.loads(limits_raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"SWC_API_DAILY_LIMITS is invalid JSON: {exc}") from exc
    result = track_api_call(provider, endpoint, metrics_dir, limits)
    result["tracked"] = True
    return result
