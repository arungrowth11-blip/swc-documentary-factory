"""
Progressive Learning System v2
Extracts structured learnings from director_review_full.json for all videos.
Writes aggregated lessons to factory/learnings.yaml.
"""
import json
import os
import re
import sys
from pathlib import Path
from datetime import datetime

try:
    import yaml
except ImportError:
    print("PyYAML missing. Install: pip install pyyaml", file=sys.stderr)
    sys.exit(1)


WORKING = Path(r"C:\SWC\working")
LEARNINGS = Path(r"C:\SWC\factory\learnings.yaml")
BACKUP = Path(r"C:\SWC\factory\learnings.yaml.backup")

# Rule ID → category mapping
RULE_CATEGORY = {
    "§5":  "script",     # truth rule
    "§12": "script",     # three act
    "§13": "script",     # retention / open loops
    "§17": "visual",     # visual contrast
    "§29": "assembly",   # climax silence
    "§32": "script",     # zero edit TTS (spelled numbers)
    "§33": "script",     # word count
    "§42": "audio",      # music
    "§43": "audio",      # audio mastering
    "§45": "script",     # subtitle style
    "§47": "visual",     # color grade
    "§48": "visual",     # graphic palette
    "§50": "visual",     # source cards
    "§53": "content",    # title/thumbnail match
    "§55": "content",    # CTA
}


def rule_to_category(rule_id):
    for prefix, cat in RULE_CATEGORY.items():
        if rule_id.startswith(prefix):
            return cat
    return "other"


def parse_folder(folder):
    """Extract date and slug from folder name like 2026-10-24_09-29_TrustLoophole."""
    name = folder.name
    parts = name.split("_")
    date = parts[0] if parts else ""
    slug = parts[-1] if len(parts) >= 3 else name
    return date, slug


def extract_from_review(review_path):
    """Parse one director_review_full.json → structured learning entry."""
    try:
        data = json.loads(review_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return {"error": f"{review_path.parent.name}: {e}"}

    folder = review_path.parent
    date, slug = parse_folder(folder)

    # Override date from metadata if available
    meta = data.get("metadata") or {}
    if isinstance(meta, dict):
        meta_date = meta.get("review_time") or meta.get("date")
        if meta_date:
            date = str(meta_date)[:10]

    # Scores
    scores = data.get("scores") or {}
    flat_scores = {k: v for k, v in scores.items() if isinstance(v, (int, float, str))}

    # Compliance audit — main source
    audit = data.get("compliance_audit") or {}
    fails, warns, passes = [], [], []
    fix_map = {}  # rule_id -> fix text from Director's own suggestion

    for rule_id, rule_data in audit.items():
        if not isinstance(rule_data, dict):
            continue
        status = str(rule_data.get("status", "")).upper()
        detail = str(rule_data.get("detail", "")).strip()
        fix = str(rule_data.get("fix", "")).strip() if rule_data.get("fix") else ""

        if status == "FAIL":
            fails.append(f"{rule_id}: {detail}")
            if fix:
                fix_map[rule_id] = fix
        elif status == "WARN":
            warns.append(f"{rule_id}: {detail}")
            if fix:
                fix_map[rule_id] = fix
        elif status == "PASS":
            passes.append(rule_id)

    # AI pass — hook
    hook_data = data.get("ai_pass1_hook") or {}
    hook_score = None
    hook_retention = None
    hook_recs = []
    if isinstance(hook_data, dict):
        hook_score = hook_data.get("hook_score") or hook_data.get("score")
        hook_retention = hook_data.get("predicted_30s_retention") or hook_data.get("retention")
        recs = hook_data.get("recommendations") or hook_data.get("improvements") or []
        if isinstance(recs, list):
            hook_recs = [str(r) for r in recs if r]

    # Actions — prioritize
    actions = data.get("actions") or {}
    high_actions, med_actions, low_actions = [], [], []
    if isinstance(actions, dict):
        for key, items in actions.items():
            if not isinstance(items, list):
                continue
            k = key.lower()
            target = high_actions if "high" in k else (
                med_actions if "med" in k else (
                    low_actions if "low" in k else None))
            if target is None:
                continue
            for item in items:
                if isinstance(item, dict):
                    txt = item.get("action") or item.get("text") or item.get("rule") or str(item)
                    target.append(str(txt))
                elif isinstance(item, str):
                    target.append(item)

    return {
        "slug": slug,
        "date": date,
        "folder": folder.name,
        "scores": flat_scores,
        "compliance": {
            "pass": len(passes),
            "warn": len(warns),
            "fail": len(fails),
        },
        "failed_rules": fails,
        "warned_rules": warns,
        "passed_rules": passes,
        "fix_suggestions": fix_map,
        "high_actions": high_actions,
        "medium_actions": med_actions,
        "low_actions": low_actions,
        "hook_score": hook_score,
        "hook_retention": hook_retention,
        "hook_recommendations": hook_recs,
    }


def build_aggregated_lessons(entries):
    """Aggregate across all videos → deduped rules per category."""
    # Track rule frequency (rule_id → list of videos that warned/failed)
    rule_freq = {}  # rule_id -> {"warn": [slugs], "fail": [slugs], "fix": str}
    hook_rules = []
    script_rules = []
    visual_rules = []
    audio_rules = []
    assembly_rules = []
    content_rules = []

    # Persistent rules from prior learnings (don't overwrite)
    prior_agg = {}
    if LEARNINGS.exists():
        try:
            prior_yaml = yaml.safe_load(LEARNINGS.read_text(encoding="utf-8"))
            if isinstance(prior_yaml, dict):
                prior_agg = prior_yaml.get("aggregated_lessons") or {}
        except (OSError, yaml.YAMLError):
            pass

    # Collect from all videos
    for entry in entries:
        if "error" in entry:
            continue
        slug = entry["slug"]
        for rule_line in entry["warned_rules"]:
            rule_id = rule_line.split(":")[0].strip()
            rule_freq.setdefault(rule_id, {"warn": [], "fail": [], "fix": "", "details": []})
            rule_freq[rule_id]["warn"].append(slug)
            detail = rule_line.split(":", 1)[1].strip() if ":" in rule_line else ""
            if detail:
                rule_freq[rule_id]["details"].append(detail)
        for rule_line in entry["failed_rules"]:
            rule_id = rule_line.split(":")[0].strip()
            rule_freq.setdefault(rule_id, {"warn": [], "fail": [], "fix": "", "details": []})
            rule_freq[rule_id]["fail"].append(slug)
            detail = rule_line.split(":", 1)[1].strip() if ":" in rule_line else ""
            if detail:
                rule_freq[rule_id]["details"].append(detail)
        # Capture fix suggestions
        for rule_id, fix in entry.get("fix_suggestions", {}).items():
            rule_freq.setdefault(rule_id, {"warn": [], "fail": [], "fix": "", "details": []})
            if not rule_freq[rule_id]["fix"]:
                rule_freq[rule_id]["fix"] = fix

        # Hook
        if entry.get("hook_score") is not None and entry["hook_score"] < 75:
            hook_rules.append(
                f"MUST target hook score 80+ (last: {entry['hook_score']}/100 from {slug})"
            )
        for rec in entry.get("hook_recommendations", []):
            txt = str(rec).strip()
            if txt and len(txt) > 20 and txt not in hook_rules:
                hook_rules.append(f"[{slug}] {txt}")

    # Convert frequency → category-specific rules
    for rule_id, info in rule_freq.items():
        cat = rule_to_category(rule_id)
        total_hits = len(info["warn"]) + len(info["fail"])
        severity = "CRITICAL" if info["fail"] else (
            "HIGH" if len(info["warn"]) >= 2 else "MEDIUM"
        )
        detail = info["details"][0] if info["details"] else ""
        fix = info["fix"] or ""
        line = f"{rule_id} [{severity}]: {detail or 'recurring issue'}"
        if fix:
            line += f" | Fix: {fix}"
        target = {
            "script": script_rules,
            "visual": visual_rules,
            "audio": audio_rules,
            "assembly": assembly_rules,
            "content": content_rules,
        }.get(cat)
        if target is not None:
            target.append(line)

    # Merge with prior aggregated lessons (deduplicate)
    def merge(prior_list, new_list):
        out = []
        seen = set()
        for item in (prior_list or []) + new_list:
            key = str(item).strip()[:100]
            if key and key not in seen:
                seen.add(key)
                out.append(item)
        return out

    return {
        "hook_rules": merge(prior_agg.get("hook_rules"), hook_rules),
        "script_rules": merge(prior_agg.get("script_rules"), script_rules),
        "visual_rules": merge(prior_agg.get("visual_rules"), visual_rules),
        "audio_rules": merge(prior_agg.get("audio_rules"), audio_rules),
        "assembly_rules": merge(prior_agg.get("assembly_rules"), assembly_rules),
        "content_rules": merge(prior_agg.get("content_rules"), content_rules),
    }


def build_improvement_priorities(entries, aggregated):
    """Build ranked priority list."""
    priorities = []
    for cat, rules in aggregated.items():
        for rule in rules:
            severity = "HIGH"
            if "[CRITICAL]" in rule:
                severity = "CRITICAL"
            elif "[MEDIUM]" in rule:
                severity = "MEDIUM"
            priorities.append({
                "priority": severity,
                "category": cat.replace("_rules", ""),
                "rule": rule,
            })
    priorities.sort(key=lambda x: {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}.get(x["priority"], 4))
    return priorities


def main():
    # Find all reviews
    reviews = sorted(WORKING.glob("*/director_review_full.json"))
    if not reviews:
        print("No director_review_full.json found in any working folder")
        return 1

    print(f"Found {len(reviews)} director reviews")
    print()

    entries = []
    for r in reviews:
        e = extract_from_review(r)
        entries.append(e)
        if "error" in e:
            print(f"  XX {e['error']}")
        else:
            c = e["compliance"]
            print(f"  OK {e['folder']}")
            print(f"      slug={e['slug']}  date={e['date']}")
            print(f"      scores: overall={e['scores'].get('overall', '?')}  "
                  f"hook_ai={e['scores'].get('ai_hook', '?')}  "
                  f"audio={e['scores'].get('audio', '?')}")
            print(f"      compliance: {c['pass']}P / {c['warn']}W / {c['fail']}F")
            if e["warned_rules"]:
                print(f"      warnings: {len(e['warned_rules'])}")
            if e["failed_rules"]:
                print(f"      fails: {len(e['failed_rules'])}")

    print()
    print("=" * 60)
    print("Aggregating lessons...")
    print("=" * 60)

    aggregated = build_aggregated_lessons(entries)
    priorities = build_improvement_priorities(entries, aggregated)

    # Count what we have
    total_rules = sum(len(v) for v in aggregated.values())
    print(f"  hook_rules:    {len(aggregated['hook_rules'])}")
    print(f"  script_rules:  {len(aggregated['script_rules'])}")
    print(f"  visual_rules:  {len(aggregated['visual_rules'])}")
    print(f"  audio_rules:   {len(aggregated['audio_rules'])}")
    print(f"  assembly_rules:{len(aggregated['assembly_rules'])}")
    print(f"  content_rules: {len(aggregated['content_rules'])}")
    print(f"  TOTAL rules:   {total_rules}")
    print(f"  Priorities:    {len(priorities)}")
    print()

    # Backup + write
    if LEARNINGS.exists():
        BACKUP.write_text(LEARNINGS.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Backup: {BACKUP}")

    # Determine version
    old_version = 1
    if LEARNINGS.exists():
        try:
            old = yaml.safe_load(LEARNINGS.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                old_version = int(old.get("version", 1))
        except (OSError, yaml.YAMLError, ValueError):
            pass
    new_version = old_version + 1

    output = {
        "version": new_version,
        "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_videos": len([e for e in entries if "error" not in e]),
        "video_history": [e for e in entries if "error" not in e],
        "aggregated_lessons": aggregated,
        "improvement_priorities": priorities,
    }

    LEARNINGS.write_text(
        yaml.safe_dump(output, sort_keys=False, allow_unicode=True, width=120),
        encoding="utf-8",
    )
    print(f"\nWrote: {LEARNINGS}")
    print(f"Version: {old_version} → {new_version}")
    print()
    print("NEXT: Verify 01_generate_script.py actually reads these rules")
    return 0


if __name__ == "__main__":
    sys.exit(main())