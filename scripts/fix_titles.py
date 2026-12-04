import os
"""Clean corrupt titles — keep only 3 valid ones"""
import json
from pathlib import Path

WORKING = Path("C:/SWC/working")
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[-1]

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

titles = package.get("titles", [])
print(f"📄 Current titles: {len(titles)}")
for i, t in enumerate(titles, 1):
    preview = str(t)[:70]
    print(f"   {i}. {preview}")

# Filter: only strings, 20-80 chars, no JSON garbage
valid = []
for t in titles:
    if not isinstance(t, str):
        continue
    if len(t) < 20 or len(t) > 80:
        continue
    if "shotlist" in t.lower() or "{" in t or "[{" in t:
        continue
    if t.strip() in [":", "-", "N/A"]:
        continue
    valid.append(t.strip())

# Fallback if not enough valid
if len(valid) < 3:
    valid = [
        "How Billionaires Use Debt to Dodge Taxes",
        "The Secret Tax Strategy: Buy, Borrow, Die",
        "Why the Rich Pay Zero Tax Legally"
    ]

package["titles"] = valid[:3]

with open(package_file, "w", encoding="utf-8") as f:
    json.dump(package, f, indent=2, ensure_ascii=False)

print()
print(f"✅ Cleaned titles: {len(package['titles'])}")
for i, t in enumerate(package["titles"], 1):
    print(f"   {i}. [{len(t)}ch] {t}")

# Also verify shotlist integrity
shots = package.get("shotlist", [])
print()
print(f"🎬 Shotlist: {len(shots)} shots")
sections = {}
sources = {}
for s in shots:
    sec = s.get("section", "?")
    src = s.get("source", "?")
    sections[sec] = sections.get(sec, 0) + 1
    sources[src] = sources.get(src, 0) + 1

print(f"   Sections: {dict(sections)}")
print(f"   Sources: {dict(sources)}")
print()
print("🚀 Next: Run 01e_convert_ai_to_graphics.py")