"""Create redacted CI diagnostics and optionally notify Telegram."""

import argparse
import json
import os
import re
import sys
from pathlib import Path

import requests


PROVIDERS = (
    {
        "name": "OpenRouter",
        "key": "OPENROUTER_API_KEY",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
    },
    {
        "name": "SambaNova",
        "key": "SAMBANOVA_API_KEY",
        "url": "https://api.sambanova.ai/v1/chat/completions",
        "model": "Meta-Llama-3.3-70B-Instruct",
    },
    {
        "name": "Mistral",
        "key": "MISTRAL_API_KEY",
        "url": "https://api.mistral.ai/v1/chat/completions",
        "model": "mistral-small-latest",
    },
    {
        "name": "DeepSeek",
        "key": "DEEPSEEK_API_KEY",
        "url": "https://api.deepseek.com/chat/completions",
        "model": "deepseek-chat",
    },
    {
        "name": "Groq",
        "key": "GROQ_API_KEY",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "model": "llama-3.3-70b-versatile",
    },
    {
        "name": "Gemini",
        "key": "GEMINI_API_KEY",
        "url": "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-2.0-flash:generateContent",
        "model": "gemini-2.0-flash",
    },
)

SENSITIVE_ENV_NAME = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH|CHAT_ID)", re.IGNORECASE
)
ENV_ASSIGNMENT = re.compile(
    r"(?m)^(\s*(?:export\s+)?[A-Za-z_][A-Za-z0-9_.-]*\s*=\s*)(.*)$"
)
LABELED_SECRET = re.compile(
    r"""(?ix)
    (?P<prefix>[A-Za-z0-9_.-]*
      (?:api[_-]?key|key|access[_-]?token|refresh[_-]?token|id[_-]?token|
         client[_-]?(?:secret|id)|bot[_-]?token|token|secret|password|
         authorization|private[_-]?key)
      [A-Za-z0-9_.-]*\s*["']?\s*[:=]\s*)
    (?:(?P<quote>["'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^\s,;}\]]+))
    """
)
BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
COMMON_SECRET = re.compile(
    r"(?i)\b(?:"
    r"AIza[0-9A-Za-z_-]{20,}|"
    r"sk-[A-Za-z0-9_-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9_]{20,}|"
    r"\d{6,}:[A-Za-z0-9_-]{20,}|"
    r"1//[A-Za-z0-9_-]{20,}"
    r")\b"
)
JWT_TOKEN = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
)

STAGE_NAMES = {
    1: "Script",
    2: "Graphics",
    3: "Voice",
    4: "Clips",
    5: "Subtitles",
    6: "Assembly",
    7: "Thumbnail",
    8: "Director Review",
    9: "Shorts",
    10: "YouTube Upload",
}
STAGE_START = re.compile(r"(?i)\bStage\s+(\d+)(?:/\d+)?\s*:\s*starting")
STAGE_FAILURE = re.compile(
    r"(?i)\b(?:StageFailed|ValidationFailed)\s*[:(]\s*([a-z_ -]+)"
)
EXCEPTION_LINE = re.compile(
    r"(?i)\b[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)\s*:\s*.+"
)
FFMPEG_ERROR = re.compile(
    r"(?i)(?:ffmpeg.*(?:error|failed)|"
    r"error while (?:opening|filtering|decoding|encoding)|"
    r"error initializing output stream|"
    r"conversion failed|"
    r"invalid data found when processing input|"
    r"could not (?:open|write|find)|"
    r"no such file or directory)"
)

TEXT_ARTIFACT_SUFFIXES = {".log", ".txt", ".json", ".md", ".yaml", ".yml"}
PACKAGE_REPORTS = (
    "director_review_full.json",
    "director_gate.json",
    "youtube_upload.json",
    "compliance_final.json",
    "compliance_report.json",
    "compliance_summary.md",
)


def load_env_file_values(env_file):
    """Read dotenv values only into memory so they can be removed from logs."""
    if not env_file:
        return []
    path = Path(env_file)
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    except OSError:
        return []

    values = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].lstrip()
        _, separator, raw_value = stripped.partition("=")
        if not separator:
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            values.append(value[1:-1])
        values.append(value)
    return values


def collect_redaction_values(env=None, env_file=None):
    env = os.environ if env is None else env
    values = [
        value
        for name, value in env.items()
        if SENSITIVE_ENV_NAME.search(name) and isinstance(value, str) and value
    ]
    values.extend(load_env_file_values(env_file))
    return sorted(set(value for value in values if value), key=len, reverse=True)


def redact_text(text, secret_values=()):
    """Redact known secret values and common credential formats."""
    redacted = str(text)
    for value in sorted(
        (value for value in secret_values if value),
        key=len,
        reverse=True,
    ):
        redacted = redacted.replace(value, "[REDACTED]")
    redacted = ENV_ASSIGNMENT.sub(r"\1[REDACTED]", redacted)

    def replace_labeled_secret(match):
        prefix = match.group("prefix")
        quote = match.group("quote")
        if quote:
            return f"{prefix}{quote}[REDACTED]{quote}"
        return f"{prefix}[REDACTED]"

    redacted = LABELED_SECRET.sub(replace_labeled_secret, redacted)
    redacted = BEARER_TOKEN.sub("Bearer [REDACTED]", redacted)
    redacted = JWT_TOKEN.sub("[REDACTED_JWT]", redacted)
    return COMMON_SECRET.sub("[REDACTED_TOKEN]", redacted)


def read_tail(path, max_bytes=96 * 1024):
    path = Path(path)
    if not path.is_file():
        return ""
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - max_bytes))
        return stream.read(max_bytes).decode("utf-8", errors="replace")


def _read_json(path, max_bytes=2 * 1024 * 1024):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > max_bytes:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def locate_package(package_dir=None, topic="", working_dir="working"):
    if package_dir:
        candidate = Path(package_dir)
        if candidate.is_dir():
            return candidate
    working = Path(working_dir)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", topic).strip("_")[:48]
    if not slug or not working.is_dir():
        return None
    matches = [
        path.parent
        for path in working.glob(f"*{slug}/documentary_package.json")
        if path.parent.name == slug or path.parent.name.endswith(f"_{slug}")
    ]
    return sorted(matches, key=lambda path: path.name)[-1] if matches else None


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "; ".join(_as_text(item) for item in value)
    if isinstance(value, dict):
        for key in ("rule", "name", "id", "message", "reason", "error"):
            if value.get(key):
                return _as_text(value[key])
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _director_findings(report):
    if not isinstance(report, dict):
        return []
    findings = []
    if report.get("_read_error"):
        findings.append(_as_text(report["_read_error"]))
    summary = report.get("compliance_summary")
    if isinstance(summary, dict):
        count = summary.get("fail_count", summary.get("fail"))
        if isinstance(count, (int, float, str)) and str(count).strip():
            findings.append(f"compliance failure count: {count}")
        blockers = summary.get("blockers", summary.get("failures", []))
        for blocker in blockers if isinstance(blockers, list) else [blockers]:
            text = _as_text(blocker).strip()
            if text:
                findings.append(f"compliance blocker: {text}")

    for key in ("blockers", "failed_rules", "compliance_failures"):
        values = report.get(key, [])
        for value in values if isinstance(values, list) else [values]:
            text = _as_text(value).strip()
            if text:
                findings.append(f"{key.replace('_', ' ')}: {text}")

    for container_name in ("compliance", "system_16_compliance", "checks"):
        container = report.get(container_name)
        entries = container if isinstance(container, list) else (
            list(container.values()) if isinstance(container, dict) else []
        )
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("status", entry.get("result", ""))).strip().lower()
            failed = (
                status in {"fail", "failed", "blocked", "error"}
                or entry.get("passed") is False
                or entry.get("pass") is False
            )
            if failed:
                label = _as_text(
                    entry.get("rule", entry.get("name", entry.get("id", "unknown rule")))
                )
                findings.append(f"failed compliance rule: {label}")

    return list(dict.fromkeys(findings))[:12]


def extract_offline_summary(
    status,
    topic,
    config_file,
    log_text,
    director_report=None,
    upload_report=None,
):
    """Produce a deterministic diagnosis without using network services."""
    normalized_status = (status or "unknown").strip().lower()
    lines = [
        "Offline CI diagnosis",
        f"Status: {normalized_status}",
        f"Topic: {topic or 'not supplied'}",
        f"Config: {config_file or 'not supplied'}",
    ]

    log_lines = [line.strip() for line in log_text.splitlines() if line.strip()]
    stage_matches = list(STAGE_START.finditer(log_text))
    stage_number = int(stage_matches[-1].group(1)) if stage_matches else None
    failure_matches = list(STAGE_FAILURE.finditer(log_text))
    if failure_matches:
        stage_name = failure_matches[-1].group(1).strip().replace("-", "_").replace(" ", "_")
        lines.append(f"Failed stage: {stage_name}")
    elif stage_number is not None:
        stage_name = STAGE_NAMES.get(stage_number, "Unknown")
        lines.append(f"Last active stage: {stage_number} ({stage_name})")
    elif normalized_status == "failure":
        lines.append(
            "Failed stage: not identified; no stage-start marker was captured in the log."
        )

    exceptions = [line for line in log_lines if EXCEPTION_LINE.search(line)]
    if exceptions:
        lines.append(f"Last Python exception: {exceptions[-1][-700:]}")

    ffmpeg_errors = [line for line in log_lines if FFMPEG_ERROR.search(line)]
    if ffmpeg_errors:
        lines.append("FFmpeg/media errors:")
        lines.extend(f"- {line[-500:]}" for line in ffmpeg_errors[-3:])

    if not exceptions and not ffmpeg_errors and normalized_status == "failure":
        generic_errors = [
            line for line in log_lines
            if re.search(r"(?i)\b(error|failed|failure|blocked)\b", line)
        ]
        if generic_errors:
            lines.append("Last captured error lines:")
            lines.extend(f"- {line[-500:]}" for line in generic_errors[-3:])
        else:
            lines.append(
                "Root cause: no exception or error line was captured; inspect the "
                "failed GitHub Actions step and confirm its output was piped to the workflow log."
            )

    findings = _director_findings(director_report)
    if findings:
        lines.append("Director/compliance findings:")
        lines.extend(f"- {finding}" for finding in findings)
    elif director_report is not None:
        lines.append("Director report: no compliance blockers were identified.")

    if isinstance(upload_report, dict):
        upload_status = upload_report.get("status")
        if isinstance(upload_status, dict):
            upload_status = upload_status.get(
                "privacyStatus", upload_status.get("status")
            )
        error = upload_report.get("error") or upload_report.get("message")
        if upload_status:
            lines.append(f"YouTube upload status: {_as_text(upload_status)}")
        if error:
            lines.append(f"YouTube upload detail: {_as_text(error)[:500]}")

    if normalized_status == "success" and not findings and not upload_report:
        lines.append("No failure or compliance blocker was found in the captured artifacts.")
    return "\n".join(lines)


def _openai_content(payload):
    choices = payload.get("choices", [])
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message", {})
    content = message.get("content", "") if isinstance(message, dict) else ""
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text", ""))
            for part in content if isinstance(part, dict)
        )
    return content if isinstance(content, str) else ""


def _gemini_content(payload):
    candidates = payload.get("candidates", [])
    if not candidates or not isinstance(candidates[0], dict):
        return ""
    content = candidates[0].get("content", {})
    parts = content.get("parts", []) if isinstance(content, dict) else []
    return "\n".join(
        str(part.get("text", ""))
        for part in parts if isinstance(part, dict) and part.get("text")
    )


def _format_bullets(text):
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    bullets = [
        re.sub(r"^(?:[-*•]|\d+[.)])\s*", "", line).strip()
        for line in lines
        if re.match(r"^(?:[-*•]|\d+[.)])\s+", line)
    ]
    if not bullets:
        bullets = [
            sentence.strip()
            for sentence in re.split(r"(?<=[.!?])\s+", " ".join(lines))
            if sentence.strip()
        ]
    return "\n".join(f"- {bullet}" for bullet in bullets[:5])[:2400]


def diagnose_with_providers(summary, env=None, post=None, secret_values=()):
    """Try configured providers in order; provider errors never escape."""
    env = os.environ if env is None else env
    requester = requests.post if post is None else post
    prompt = (
        "Diagnose this CI failure using only the supplied evidence. Return 3-5 "
        "concise, ordered bullet points: the likely cause and concrete next fixes. "
        "Do not repeat credentials or invent facts.\n\n"
        + summary[:12000]
    )
    attempts = []
    for provider in PROVIDERS:
        api_key = env.get(provider["key"])
        if not api_key:
            attempts.append(f"{provider['name']}: skipped (key unset)")
            continue
        try:
            if provider["name"] == "Gemini":
                response = requester(
                    provider["url"],
                    params={"key": api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 700},
                    },
                    timeout=(3, 8),
                )
            else:
                response = requester(
                    provider["url"],
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": provider["model"],
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.2,
                        "max_tokens": 700,
                    },
                    timeout=(3, 8),
                )
        except requests.RequestException:
            attempts.append(f"{provider['name']}: timeout/network error")
            continue

        if response.status_code != 200:
            attempts.append(f"{provider['name']}: HTTP {response.status_code}")
            continue
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            attempts.append(f"{provider['name']}: invalid response")
            continue
        if not isinstance(payload, dict):
            attempts.append(f"{provider['name']}: invalid response")
            continue
        content = (
            _gemini_content(payload)
            if provider["name"] == "Gemini"
            else _openai_content(payload)
        )
        diagnosis = _format_bullets(content) if content else ""
        diagnosis = redact_text(diagnosis, secret_values)
        if diagnosis:
            attempts.append(f"{provider['name']}: diagnosis returned")
            return provider["name"], diagnosis, attempts
        attempts.append(f"{provider['name']}: empty response")
    return None, None, attempts


def split_message(text, limit=3900):
    remaining = text
    chunks = []
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit + 1)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def send_telegram(token, chat_id, message, post=None, secret_values=()):
    requester = requests.post if post is None else post
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    message = redact_text(message, secret_values)
    for chunk in split_message(message):
        try:
            response = requester(
                url,
                json={
                    "chat_id": chat_id,
                    "text": chunk,
                    "disable_web_page_preview": True,
                },
                timeout=(3, 8),
            )
            if response.status_code != 200:
                print(f"Telegram notification failed (HTTP {response.status_code}).")
                return False
            payload = response.json()
        except (requests.RequestException, ValueError, json.JSONDecodeError):
            print("Telegram notification failed (network or response error).")
            return False
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            print("Telegram notification failed (API rejected the message).")
            return False
    return True


def sanitize_artifact_files(logs_dir, package_dir, secret_values):
    paths = set()
    logs = Path(logs_dir) if logs_dir else None
    if logs and logs.is_dir():
        paths.update(
            path for path in logs.rglob("*")
            if path.is_file() and path.suffix.lower() in TEXT_ARTIFACT_SUFFIXES
        )
    if package_dir:
        package = Path(package_dir)
        paths.update(
            package / name for name in PACKAGE_REPORTS
            if (package / name).is_file()
        )
    sanitized = []
    for path in sorted(paths):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            path.write_text(redact_text(text, secret_values), encoding="utf-8")
        except OSError:
            continue
        sanitized.append(path)
    return sanitized


def _read_reports(package_dir, secret_values):
    if not package_dir:
        return None, None
    review_path = Path(package_dir) / "director_review_full.json"
    upload_path = Path(package_dir) / "youtube_upload.json"
    review = _read_json(review_path)
    upload = _read_json(upload_path)
    if review is None and review_path.is_file():
        return {"_read_error": "Director report exists but is unreadable or oversized"}, upload
    if isinstance(upload, dict):
        upload = json.loads(redact_text(json.dumps(upload), secret_values))
    return review, upload


def _collect_logs(log_file, logs_dir, secret_values):
    log_parts = []
    if log_file:
        content = read_tail(log_file)
        if content:
            log_parts.append(content)
    directory = Path(logs_dir) if logs_dir else None
    if directory and directory.is_dir():
        others = sorted(
            (
                path for path in directory.glob("*.log")
                if not log_file or path.resolve() != Path(log_file).resolve()
            ),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for path in others[:4]:
            content = read_tail(path, max_bytes=48 * 1024)
            if content:
                log_parts.append(f"--- {path.name} ---\n{content}")
    return redact_text("\n".join(log_parts), secret_values)


def _run_url(env):
    if env.get("CI_WORKFLOW_RUN_URL"):
        return env["CI_WORKFLOW_RUN_URL"]
    server = env.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    repository = env.get("GITHUB_REPOSITORY", "")
    run_id = env.get("GITHUB_RUN_ID", "")
    return f"{server}/{repository}/actions/runs/{run_id}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize-artifacts-only", action="store_true")
    parser.add_argument("--status", default=os.environ.get("CI_RUN_STATUS", "unknown"))
    parser.add_argument("--run-url", default=os.environ.get("CI_WORKFLOW_RUN_URL", ""))
    parser.add_argument("--topic", default=os.environ.get("CI_TOPIC", ""))
    parser.add_argument("--config-file", default=os.environ.get("CI_CONFIG_FILE", ""))
    parser.add_argument(
        "--package-dir",
        default=os.environ.get("CI_PACKAGE_DIR") or os.environ.get("SWC_PACKAGE_DIR"),
    )
    parser.add_argument(
        "--working-dir", default=os.environ.get("SWC_WORKING_DIR", "working")
    )
    parser.add_argument(
        "--logs-dir", default=os.environ.get("CI_LOGS_DIR", "factory/logs")
    )
    parser.add_argument(
        "--log-file",
        default=os.environ.get(
            "CI_LOG_FILE", "factory/logs/workflow_run.log"
        ),
    )
    parser.add_argument(
        "--env-file", default=os.environ.get("CI_ENV_FILE", "config/.env")
    )
    args = parser.parse_args(argv)
    env = os.environ
    redaction_values = collect_redaction_values(env, args.env_file)
    package_dir = locate_package(args.package_dir, args.topic, args.working_dir)

    if args.sanitize_artifacts_only:
        files = sanitize_artifact_files(args.logs_dir, package_dir, redaction_values)
        print(f"Sanitized {len(files)} debug artifact file(s).")
        return 0

    try:
        log_text = _collect_logs(args.log_file, args.logs_dir, redaction_values)
        director_report, upload_report = _read_reports(package_dir, redaction_values)
        offline = extract_offline_summary(
            args.status,
            args.topic,
            args.config_file,
            log_text,
            director_report,
            upload_report,
        )
        offline = redact_text(offline, redaction_values)
        diagnosis = None
        provider_name = None
        attempts = []
        if args.status.strip().lower() == "failure":
            context = offline + "\n\nRedacted workflow log tail:\n" + log_text[-12000:]
            provider_name, diagnosis, attempts = diagnose_with_providers(
                context, env=env, secret_values=redaction_values
            )
        status_text = args.status.strip().upper() or "UNKNOWN"
        message_parts = [
            f"SWC Factory: {status_text}",
            f"Topic: {args.topic or 'not supplied'}",
            f"Run: {args.run_url or _run_url(env)}",
            "",
            offline,
        ]
        if diagnosis:
            message_parts.extend(["", f"AI diagnosis ({provider_name}):", diagnosis])
        elif status_text == "FAILURE":
            message_parts.extend([
                "",
                "AI diagnosis unavailable; the offline diagnosis above is complete.",
            ])
            if attempts:
                message_parts.append(
                    "Provider attempts: " + "; ".join(attempts[:6])
                )
        message = redact_text("\n".join(message_parts), redaction_values)

        bot_token = env.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = env.get("TELEGRAM_CHAT_ID", "")
        if bot_token and chat_id:
            if not send_telegram(
                bot_token, chat_id, message, secret_values=redaction_values
            ):
                print("Continuing after Telegram delivery failure.")
        else:
            print("Telegram notification skipped (credentials are not configured).")
        print(offline)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        safe_error = redact_text(str(exc), redaction_values)
        print(f"CI diagnosis degraded: {safe_error}")
        print(
            redact_text(
                f"Offline CI diagnosis\nStatus: {args.status}\n"
                "Root cause: diagnostic artifact processing failed; inspect the "
                "redacted workflow log artifact.",
                redaction_values,
            )
        )
    finally:
        sanitize_artifact_files(args.logs_dir, package_dir, redaction_values)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
