"""
SWC Factory - Learnings System (v2 - robust UTF-8)
Reads/writes learnings.yaml, handles corruption gracefully.
"""
import yaml
from pathlib import Path
from datetime import datetime

LEARNINGS_FILE = Path(__file__).parent / "learnings.yaml"

DEFAULT_DATA = {
    "version": 1,
    "video_history": [],
    "aggregated_lessons": {
        "hook_rules": [
            "MUST start with: 'In [year], [person] [did specific action]. [Surprising result]?'",
            "MUST include named billionaire (Musk, Buffett, Bezos)",
            "MUST include contradiction (zero tax, paid nothing, less than secretary)",
            "MUST mention mechanism (loophole, borrow, trust, strategy)",
            "NO preamble, NO 'Imagine', NO 'Welcome'",
            "First sentence under 20 words",
        ],
        "script_rules": [
            "Word count: target 1500 (avoid 1642 upper-limit)",
            "Spell out ALL numbers in words (zero numeric digits)",
            "Include 3+ open loop questions",
            "Include worker vs billionaire comparison",
            "End with 3 CTA lines: subscribe, like, support",
            "No 'Act One' headers or markdown in full_text",
        ],
        "visual_rules": [
            "ALWAYS include 1-2 source card graphics (S16-50 fix)",
            "Source card example: 'Source: ProPublica IRS Files, 2021' graphic",
            "Warm color grade required (never neutral)",
            "Contrast 1.15+ for cinematic feel",
        ],
        "assembly_rules": [
            "Climax silence: position from shotlist climax section, NOT hardcoded 80%",
            "Verify silence lands at actual climax timestamp",
            "Music ducking under voice (sidechain)",
        ],
        "content_rules": [
            "Title: no '(Shocking Truth)' clickbait",
            "Thumbnail: face + big number + contrast",
            "Description: numeric figures (2021, $150B) not spelled out",
        ],
    },
    "improvement_priorities": [
        "S16-50 source cards: HIGH - failed in video #1, must never fail again",
        "S16-29 climax silence: MEDIUM - position detection needed",
        "Hook quality: MEDIUM - 7/10 acceptable, aim for 8+",
        "Color grade: LOW - already strong (8/10)",
    ],
}


def load_learnings():
    """Load all learnings. Returns default if file missing or corrupted."""
    if not LEARNINGS_FILE.exists():
        return DEFAULT_DATA.copy()

    try:
        with open(LEARNINGS_FILE, "rb") as f:
            raw = f.read()

        # Strip common control bytes that break YAML
        raw = raw.replace(b"\x00", b"").replace(b"\x1a", b"").replace(b"\x1A", b"")
        raw = raw.replace(b"\x15", b"").replace(b"\xcd", b"")

        # Try UTF-8
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = raw.decode("utf-8-sig")  # Handle BOM
            except UnicodeDecodeError:
                text = raw.decode("latin-1", errors="replace")

        data = yaml.safe_load(text)
        if data is None or not isinstance(data, dict):
            print("Warning: learnings.yaml empty/invalid, using default")
            return DEFAULT_DATA.copy()

        # Ensure required keys
        for k, v in DEFAULT_DATA.items():
            if k not in data:
                data[k] = v

        return data

    except Exception as e:
        print(f"Warning: learnings.yaml corrupted ({e}), using default")
        return DEFAULT_DATA.copy()


def save_learnings(data):
    """Save learnings as UTF-8 with BOM stripping."""
    with open(LEARNINGS_FILE, "w", encoding="utf-8", newline="\n") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)


def get_hook_prompt():
    rules = load_learnings().get("aggregated_lessons", {}).get("hook_rules", [])
    return "HOOK RULES (from past videos):\n" + "\n".join(f"- {r}" for r in rules)


def get_script_prompt():
    rules = load_learnings().get("aggregated_lessons", {}).get("script_rules", [])
    return "SCRIPT RULES (from past videos):\n" + "\n".join(f"- {r}" for r in rules)


def get_visual_prompt():
    rules = load_learnings().get("aggregated_lessons", {}).get("visual_rules", [])
    return "VISUAL RULES (from past videos):\n" + "\n".join(f"- {r}" for r in rules)


def get_failed_rules():
    failed = []
    for video in load_learnings().get("video_history", []):
        for rule in video.get("failed_rules", []):
            failed.append(rule)
    return failed


def add_video_lessons(slug, date, scores, compliance, lessons, priorities):
    """Add a new video's lessons to the database."""
    data = load_learnings()

    data["video_history"].append({
        "slug": slug,
        "date": date,
        "scores": scores,
        "compliance": {
            "pass": compliance.get("pass", 0),
            "warn": compliance.get("warn", 0),
            "fail": compliance.get("fail", 0),
        },
        "failed_rules": lessons.get("failed_rules", []),
        "warned_rules": lessons.get("warned_rules", []),
        "passed_rules": lessons.get("passed_rules", []),
    })

    if "improvement_priorities" not in data:
        data["improvement_priorities"] = []
    data["improvement_priorities"].extend(priorities)

    save_learnings(data)


def print_summary():
    data = load_learnings()
    print("=" * 60)
    print("LEARNINGS SUMMARY")
    print("=" * 60)
    print(f"Videos analyzed: {len(data.get('video_history', []))}")
    print(f"Failed rules tracked: {len(get_failed_rules())}")
    print(f"Improvement priorities: {len(data.get('improvement_priorities', []))}")
    print()
    print("Hook rules:")
    for r in data.get("aggregated_lessons", {}).get("hook_rules", []):
        print(f"  - {r}")
    print()
    print("Failed rules (never repeat):")
    for r in get_failed_rules():
        print(f"  [X] {r}")


if __name__ == "__main__":
    print_summary()
