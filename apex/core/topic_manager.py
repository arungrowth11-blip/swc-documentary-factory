from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml


def _normalise_topic(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("topic", "")
    return str(value or "").strip()


def _read_queue(path: Path) -> list[str]:
    if not path.is_file():
        return []
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if isinstance(value, dict):
        value = value.get("topics", [])
    if not isinstance(value, list):
        raise ValueError(f"Topic queue must be a list or contain a 'topics' list: {path}")
    topics = [_normalise_topic(item) for item in value]
    return [topic for topic in topics if len(topic) >= 5]


def _read_used(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    value = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(value, list):
        rows = value
    elif isinstance(value, dict):
        rows = value.get("used_topics", value.get("topics", []))
    else:
        raise ValueError(f"Used topics file must contain a JSON object or list: {path}")
    if not isinstance(rows, list):
        raise ValueError(f"Used topics collection must be a list: {path}")
    return {topic.casefold() for topic in (_normalise_topic(item) for item in rows) if topic}


def _atomic_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    return path


def mark_topic_used(channel_dir: Path, topic: str, project_id: str) -> Path:
    clean_topic = str(topic).strip()
    if len(clean_topic) < 5:
        raise ValueError("A topic must contain at least five characters.")
    if not str(project_id).strip():
        raise ValueError("project_id must not be empty.")
    directory = Path(channel_dir)
    path = directory / "used_topics.json"
    rows: list[dict[str, str]] = []
    if path.is_file():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            existing_rows = existing.get("used_topics", existing.get("topics", []))
        elif isinstance(existing, list):
            existing_rows = existing
        else:
            raise ValueError("used_topics.json has an unsupported structure.")
        for row in existing_rows:
            if isinstance(row, dict):
                rows.append({"topic": _normalise_topic(row), "project_id": str(row.get("project_id", "")),
                    "used_at": str(row.get("used_at", ""))})
            else:
                rows.append({"topic": _normalise_topic(row), "project_id": "", "used_at": ""})
    if clean_topic.casefold() not in {row["topic"].casefold() for row in rows}:
        rows.append({"topic": clean_topic, "project_id": str(project_id),
            "used_at": datetime.now(timezone.utc).isoformat()})
    return _atomic_json(path, {"version": 1, "used_topics": rows})


def resolve_topic(requested: str, channel_dir: Path, niche: str, router: Optional[Any] = None) -> tuple[str, bool]:
    explicit = str(requested or "").strip()
    if explicit and explicit.casefold() != "auto":
        if len(explicit) < 5:
            raise ValueError("Explicit topic must contain at least five characters.")
        return explicit, False

    directory = Path(channel_dir)
    used = _read_used(directory / "used_topics.json")
    for candidate in _read_queue(directory / "topics_queue.yaml"):
        if candidate.casefold() not in used:
            return candidate, True

    owns_router = router is None
    if owns_router:
        from apex.providers.llm.router import FreeTierLLMRouter
        router = FreeTierLLMRouter()
    system_prompt = (
        "You are a documentary commissioning editor. Return exactly one original, specific, "
        "fact-checkable niche documentary topic as plain text. No numbering, explanation, or quotes."
    )
    user_prompt = (
        f"Channel niche: {niche}. Propose one high-retention documentary investigation topic. "
        f"Do not repeat or closely paraphrase these already-used topics: {sorted(used)}."
    )
    errors: list[str] = []
    try:
        for _attempt in range(3):
            response, _provider = router.generate_text(system_prompt, user_prompt, temperature=0.75, max_tokens=80)
            lines = str(response or "").strip().splitlines()
            raw_candidate = lines[0] if lines else ""
            candidate = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw_candidate).strip(" \"'“”")
            if len(candidate) >= 5 and candidate.casefold() not in used:
                return candidate, True
            errors.append(candidate)
            user_prompt += " Your previous suggestion was already used or invalid; provide a different topic."
        raise RuntimeError(f"Free LLM router did not produce a fresh topic after three attempts: {errors!r}")
    finally:
        if owns_router:
            router.close()
