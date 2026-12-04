"""
SWC Factory - Extract Learnings
Reads director_review_full.json after each video,
extracts lessons, updates learnings.yaml automatically.
"""
import json
import sys
from pathlib import Path
from datetime import datetime
from learnings import add_video_lessons, load_learnings, save_learnings


def extract_from_review(review_json_path):
    """Extract lessons from a director review JSON file."""
    with open(review_json_path, "r", encoding="utf-8") as f:
        review = json.load(f)

    scores = review.get("scores", {})
    compliance = review.get("compliance_summary", {})
    audit = review.get("compliance_audit", {})
    meta = review.get("metadata", {})

    slug = meta.get("video_name", "unknown").replace(".mp4", "")

    # Extract failed/warned/passed rules
    failed_rules = []
    warned_rules = []
    passed_rules = []

    for rule_name, rule_data in audit.items():
        status = rule_data.get("status", "")
        detail = rule_data.get("detail", "")
        if status == "FAIL":
            failed_rules.append(f"{rule_name}: {detail}")
        elif status == "WARN":
            warned_rules.append(f"{rule_name}: {detail}")
        elif status == "PASS":
            passed_rules.append(rule_name)

    # Build scores dict
    scores_clean = {
        "overall": scores.get("overall", 0),
        "grade": scores.get("grade", "?"),
        "hook": scores.get("ai_hook", 0) // 10,
        "visual_ai": scores.get("ai_visual", 0) // 10,
        "visual_local": scores.get("visual_local", 0),
        "audio": scores.get("audio", 0),
        "structure": scores.get("structure_local", 0),
        "content": scores.get("content", 0),
        "compliance_percent": scores.get("compliance", 0),
    }

    # Build auto-priorities from failed rules
    priorities = []
    for rule in failed_rules:
        if "50" in rule:
            priorities.append("50: MUST include source_card graphics in shotlist")
        if "29" in rule:
            priorities.append("29: Silence position must match shotlist climax")
        if "32" in rule:
            priorities.append("32: Spell out ALL numbers as words (0 numeric chars)")
        if "33" in rule:
            priorities.append("33: Target 1500 words, avoid 1642 upper limit")
        if "47" in rule:
            priorities.append("47: Strong warm color grade required")
        if "53" in rule:
            priorities.append("53: Thumbnail text_overlay mandatory")

    print("=" * 60)
    print("EXTRACTED LEARNINGS")
    print("=" * 60)
    print(f"Slug: {slug}")
    print(f"Overall: {scores_clean['overall']}/100 ({scores_clean['grade']})")
    print(f"Compliance: {compliance.get('pass', 0)} PASS / {compliance.get('warn', 0)} WARN / {compliance.get('fail', 0)} FAIL")
    print()
    if failed_rules:
        print("FAILED RULES:")
        for r in failed_rules:
            print(f"  [X] {r}")
    if warned_rules:
        print("WARNED RULES:")
        for r in warned_rules:
            print(f"  [!] {r}")
    print()

    # Add to learnings.yaml
    add_video_lessons(
        slug=slug,
        date=datetime.now().strftime("%Y-%m-%d"),
        scores=scores_clean,
        compliance=compliance,
        lessons={
            "failed_rules": failed_rules,
            "warned_rules": warned_rules,
            "passed_rules": passed_rules,
        },
        priorities=priorities,
    )

    print("=" * 60)
    print("SAVED to learnings.yaml")
    print("=" * 60)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        review_path = Path(sys.argv[1])
    else:
        print("Usage: python extract_learnings.py <path_to_director_review.json>")
        print("Or auto-detect latest review:")
        working = Path("C:/SWC/working")
        reviews = list(working.glob("*/director_review_full.json"))
        if not reviews:
            print("No reviews found")
            sys.exit(1)
        reviews.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        review_path = reviews[0]

    if not review_path.exists():
        print(f"Not found: {review_path}")
        sys.exit(1)

    print(f"Reading: {review_path}")
    print()
    extract_from_review(review_path)
