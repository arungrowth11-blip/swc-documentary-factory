"""
Post-Stage-1 SEO fixer. Fixes truncated description + short tags.
Run manually after Stage 1 (or wire into v13.py later).
"""
from pathlib import Path
import json, re, os, sys

WORKING = Path(os.environ.get("SWC_WORKING_DIR", "C:/SWC/working"))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "")
OVERRIDE = os.environ.get("SWC_PACKAGE_DIR")


def find_package():
    if OVERRIDE:
        p = Path(OVERRIDE) / "documentary_package.json"
        if p.exists(): return p
    if TOPIC_SLUG:
        c = sorted(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
        if c: return c[0]
    c = sorted(WORKING.glob("2026-*/documentary_package.json"),
               key=lambda p: p.stat().st_mtime, reverse=True)
    return c[0] if c else None


def is_broken(desc):
    if not isinstance(desc, str): return True
    if len(desc) < 300: return True
    stripped = desc.rstrip()
    if stripped and stripped[-1] not in ".!?।": return True
    return False


def build_fallback(pkg):
    titles = pkg.get("titles") or []
    title = titles[0] if isinstance(titles, list) and titles else "this documentary"
    hook = pkg.get("hook", "")
    lead = hook.strip() if isinstance(hook, str) and len(hook) > 50 else title
    mechs = []
    for s in pkg.get("shotlist", []):
        if s.get("section") == "act2":
            beat = str(s.get("information_beat") or "").strip()
            if beat and len(beat) > 15 and beat not in mechs:
                mechs.append(beat)
    mech_text = ""
    if mechs:
        mech_text = "\n\nWe explore:\n" + "\n".join(f"• {m}" for m in mechs[:3])
    return (
        f"{lead}\n\n"
        f"In this documentary, we investigate {title} — "
        f"the mechanisms, the evidence, and why it matters.{mech_text}\n\n"
        f"Sovereign Wealth Corp — revealing the systems behind modern wealth."
    ).strip()


def main():
    pkg_path = find_package()
    if not pkg_path:
        print("[post-stage1] No package found", file=sys.stderr)
        return 1
    
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    changed = False
    
    if "seo" not in pkg or not isinstance(pkg.get("seo"), dict):
        pkg["seo"] = {}
    
    desc = pkg["seo"].get("description", "")
    if is_broken(desc):
        new_desc = build_fallback(pkg)
        pkg["seo"]["description"] = new_desc
        print(f"[post-stage1] Description FIXED: {len(desc)} -> {len(new_desc)} chars")
        changed = True
    else:
        print(f"[post-stage1] Description OK ({len(desc)} chars)")
    
    tags = pkg["seo"].get("tags", [])
    if not isinstance(tags, list) or len(tags) < 5:
        titles = pkg.get("titles") or []
        title_str = str(titles[0]) if titles else "documentary"
        words = [w.lower() for w in re.findall(r'\b[A-Za-z]{4,}\b', title_str)][:10]
        pkg["seo"]["tags"] = list(dict.fromkeys(words + [
            "documentary", "finance", "investigation", "wealth", "money"
        ]))[:15]
        print(f"[post-stage1] Tags FIXED")
        changed = True
    
    if changed:
        pkg_path.write_text(json.dumps(pkg, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[post-stage1] Package updated: {pkg_path}")
        
        seo_txt = pkg_path.parent / "seo.txt"
        if seo_txt.exists():
            seo = pkg["seo"]
            new_content = (
                "=" * 74 + "\nYOUTUBE SEO PACKAGE\n" + "=" * 74 + "\n\n"
                "DESCRIPTION:\n" + "-" * 74 + "\n" +
                str(seo.get("description", "")) + "\n\n" +
                "=" * 74 + "\n\nTAGS:\n" + "-" * 74 + "\n" +
                ", ".join(seo.get("tags", [])) + "\n"
            )
            seo_txt.write_text(new_content, encoding="utf-8")
            print(f"[post-stage1] seo.txt updated")
    else:
        print("[post-stage1] No changes needed")
    return 0


if __name__ == "__main__":
    sys.exit(main())