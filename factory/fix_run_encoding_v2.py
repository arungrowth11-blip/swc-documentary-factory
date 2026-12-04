"""
Fix run.py encoding - surgical line-level replacements.
Handles variations in whitespace/formatting.
"""
import shutil
import re
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.pre_encoding_v2")

print("=" * 60)
print("FIX run.py - Surgical line-level encoding fix")
print("=" * 60)

if not RUN_FILE.exists():
    print(f"XX Not found: {RUN_FILE}")
    exit(1)

if not BACKUP.exists():
    shutil.copy(RUN_FILE, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

with open(RUN_FILE, "rb") as f:
    raw = f.read()

# Strip corrupt bytes
raw = raw.replace(b"\xcd", b"").replace(b"\x15", b"")
raw = raw.replace(b"\x1a", b"").replace(b"\x1A", b"").replace(b"\x00", b"")
content = raw.decode("utf-8", errors="replace")

changes = []

# FIX 1: Add env vars for UTF-8 in child process
# Look for the line that sets SWC_TOPIC_SLUG in env
if 'env["PYTHONIOENCODING"]' not in content:
    old1 = 'env["SWC_TOPIC_SLUG"] = topic_slug'
    new1 = (
        'env["SWC_TOPIC_SLUG"] = topic_slug\n'
        '    env["PYTHONIOENCODING"] = "utf-8"\n'
        '    env["PYTHONUTF8"] = "1"'
    )
    if old1 in content:
        content = content.replace(old1, new1, 1)
        changes.append("Added PYTHONIOENCODING + PYTHONUTF8 env vars")
    else:
        print("XX env SWC_TOPIC_SLUG pattern not found")
        for i, line in enumerate(content.split("\n"), 1):
            if "SWC_TOPIC_SLUG" in line:
                print(f"   Line {i}: {line.strip()}")
        exit(1)

# FIX 2: Change text=True to encoding="utf-8", errors="replace"
# This is the critical fix - text=True uses locale (cp1252)
if 'encoding="utf-8"' not in content and "text=True" in content:
    # Replace all occurrences of text=True in subprocess.run context
    old2 = "capture_output=True, text=True,"
    new2 = 'capture_output=True, encoding="utf-8", errors="replace",'
    if old2 in content:
        count = content.count(old2)
        content = content.replace(old2, new2)
        changes.append(f'Replaced {count} x "text=True" with encoding="utf-8"')

    # Also handle other text=True variants
    old2b = "text=True,"
    if old2b in content and "encoding=" not in content.split(old2b)[0][-50:]:
        # Only replace text=True that isn't already paired with encoding
        # Find all text=True and check if nearby has encoding
        lines = content.split("\n")
        replaced_alt = 0
        for i, line in enumerate(lines):
            if "text=True" in line and "encoding=" not in line:
                lines[i] = line.replace("text=True", 'encoding="utf-8", errors="replace"')
                replaced_alt += 1
        if replaced_alt > 0:
            content = "\n".join(lines)
            changes.append(f'Line-level replaced {replaced_alt} more text=True')

# Check if already fully fixed
if 'encoding="utf-8"' in content and 'PYTHONIOENCODING' in content:
    print("OK All fixes present")
else:
    print("WARN Some fixes missing, checking...")

# Write
with open(RUN_FILE, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

# Verify
with open(RUN_FILE, "r", encoding="utf-8") as f:
    v = f.read()

ok1 = "PYTHONIOENCODING" in v
ok2 = "PYTHONUTF8" in v
ok3 = 'encoding="utf-8"' in v

print()
print("=" * 60)
print("CHANGES APPLIED:")
for c in changes:
    print(f"  + {c}")
print()
print("VERIFICATION:")
print(f"  {'OK' if ok1 else 'XX'} PYTHONIOENCODING in file")
print(f"  {'OK' if ok2 else 'XX'} PYTHONUTF8 in file")
print(f"  {'OK' if ok3 else 'XX'} encoding=utf-8 in file")
print("=" * 60)

if not (ok1 and ok2 and ok3):
    print()
    print("XX Not fully patched. Showing relevant lines:")
    for i, line in enumerate(v.split("\n"), 1):
        if "subprocess" in line or "env[" in line or "text=" in line or "encoding" in line:
            print(f"   {i}: {line.strip()[:100]}")
    exit(1)

print("OK FULLY PATCHED")
