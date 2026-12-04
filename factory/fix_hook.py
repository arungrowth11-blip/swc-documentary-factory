"""
Fix hook field to match step-up basis topic.
Full_text is already correct.
"""
import json
import glob
from pathlib import Path

WORKING = Path("C:/SWC/working")
candidates = list(WORKING.glob("*StepUpBasis*/documentary_package.json"))
if not candidates:
    print("XX Package not found")
    exit(1)
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
pkg_file = candidates[0]
pkg = json.load(open(pkg_file, encoding="utf-8"))

print(f"Package: {pkg_file.parent.name}")
print(f"Current hook: {pkg['hook'][:100]}...")
print()

# New hook matching step-up basis topic
new_hook = (
    "When a billionaire dies, the step-up in basis rule erases billions in capital gains tax. "
    "Warren Buffett has said he will give away ninety-nine percent of his fortune. "
    "But the one percent he keeps passes to his heirs with zero capital gains tax. "
    "That is the step-up basis loophole, and it costs the United States Treasury billions every year."
)

pkg["hook"] = new_hook

with open(pkg_file, "w", encoding="utf-8") as f:
    json.dump(pkg, f, indent=2, ensure_ascii=False)

print(f"OK Hook updated")
print(f"New hook: {new_hook[:120]}...")
print()

# Verify script body still step-up
text = pkg["script"]["full_text"].lower()
print(f"Script body verification:")
print(f"  'step-up' mentions: {text.count('step-up') + text.count('step up')}")
print(f"  'basis' mentions: {text.count('basis')}")
print(f"  'inheritance' mentions: {text.count('inheritance')}")
print(f"  'death' mentions: {text.count('death')}")
print(f"  'buy borrow die' mentions: {text.count('buy borrow die')}")
