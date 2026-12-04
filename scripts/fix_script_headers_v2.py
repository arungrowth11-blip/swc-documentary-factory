import os
"""
Fix full_text:
1. Strip "Act One/Two/Three" headers, "---", "**" markers
2. Prepend strong hook from `hook` field
3. Dedupe if hook already exists
4. Validate word count
"""
import json
import re
from pathlib import Path

WORKING = Path("C:/SWC/working")
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("🔧 SCRIPT CLEANUP v2 — Strong Hook + Header Strip")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

hook_field = package.get("hook", "").strip()
original = package["script"]["full_text"]
original_wc = len(original.split())

print(f"📄 Original: {len(original)} chars, {original_wc} words")
print(f"🎣 Hook field: {hook_field[:100]}...")
print()

# ============================================================
# STEP 1: Clean full_text
# ============================================================
lines = original.split("\n")
clean_lines = []
removed = []

for line in lines:
    stripped = line.strip()

    if not stripped:
        clean_lines.append("")
        continue

    # Skip pure separators
    if re.match(r'^[-_=*]{3,}$', stripped):
        removed.append(f"RULE: {stripped[:40]}")
        continue

    # Skip header lines wrapped in **
    if stripped.startswith("**") and stripped.endswith("**") and len(stripped) < 80:
        removed.append(f"HEADER: {stripped[:50]}")
        continue

    # Skip standalone headers
    header_patterns = [
        r'^Act\s+(One|Two|Three|Four|1|2|3|4)\s*[–—\-:].*$',
        r'^Act\s+(One|Two|Three|Four)\s*$',
        r'^Climax\s*$',
        r'^Hook\s*$',
        r'^Introduction\s*$',
        r'^Conclusion\s*$',
        r'^Final Reframe.*$',
        r'^The Illusion\s*$',
        r'^The Machine\s*$',
        r'^The Revelation\s*$',
    ]
    matched = False
    for pat in header_patterns:
        if re.match(pat, stripped, re.IGNORECASE):
            removed.append(f"HEADER: {stripped[:60]}")
            matched = True
            break
    if matched:
        continue

    # Inline cleanup
    cleaned = re.sub(r'\*\*', '', stripped)
    cleaned = re.sub(r'\s*---\s*', ' ', cleaned)  # inline ---
    cleaned = re.sub(r'\s*Act\s+(One|Two|Three)[^a-zA-Z]*', ' ', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'[ \t]{2,}', ' ', cleaned).strip()

    if cleaned:
        clean_lines.append(cleaned)

body = "\n".join(clean_lines).strip()
body = re.sub(r'\n{3,}', '\n\n', body)

# ============================================================
# STEP 2: Check if hook already at start of body
# ============================================================
# Take first 60 chars of hook (lowercase) and check
hook_start = hook_field[:60].lower()
body_start = body[:100].lower()

hook_already_present = hook_start in body_start

print(f"🗑️  Removed items:")
for r in removed:
    print(f"   • {r}")
print()

print(f"🔍 Hook check:")
print(f"   Hook starts: {hook_field[:60]}...")
print(f"   Body starts: {body[:60]}...")
print(f"   Hook in body: {'✅ YES' if hook_already_present else '❌ NO — will prepend'}")
print()

# ============================================================
# STEP 3: Build final script
# ============================================================
if hook_already_present:
    new_script = body
else:
    # Remove any duplicate sentences from body start that might overlap with hook
    # Simple approach: just prepend
    new_script = hook_field + " " + body

new_wc = len(new_script.split())

print(f"📊 Word count: {original_wc} → {new_wc} ({new_wc - original_wc:+d})")

if 1400 <= new_wc <= 1700:
    print(f"✅ Word count OK")
elif new_wc < 1400:
    print(f"⚠️  Below 1400 — may fail §33")
elif new_wc > 1700:
    print(f"⚠️  Above 1700 — trim may be needed")

# ============================================================
# STEP 4: Final safety — verify no headers remain
# ============================================================
final_checks = {
    "Act One": "Act One" in new_script,
    "Act Two": "Act Two" in new_script,
    "Act Three": "Act Three" in new_script,
    "**": "**" in new_script,
    "---": "---" in new_script,
    "The Machine": "The Machine" in new_script,
    "The Revelation": "The Revelation" in new_script,
}

print()
print(f"🔍 Final verification:")
all_clean = True
for k, v in final_checks.items():
    status = "❌ FOUND" if v else "✅ Clean"
    print(f"   {k:15} : {status}")
    if v:
        all_clean = False

# ============================================================
# STEP 5: Save
# ============================================================
package["script"]["full_text"] = new_script
package["script"]["word_count"] = new_wc

with open(package_file, "w", encoding="utf-8") as f:
    json.dump(package, f, indent=2, ensure_ascii=False)

print()
print("=" * 74)
print("✅ SAVED")
print("=" * 74)
print()
print(f"📄 New word count: {new_wc}")
print()
print("📄 First 400 chars:")
print("-" * 74)
print(new_script[:400])
print("-" * 74)
print()
print("🚀 Next steps (sequential):")
print("   1. python 02b_generate_english_voice.py    (2 min)")
print("   2. python 20b_srt_english.py               (5 sec)")
print("   3. python 21b_srt_hindi.py                 (2 min)")
print("   4. Then assembly (I'll give you code)")
print()