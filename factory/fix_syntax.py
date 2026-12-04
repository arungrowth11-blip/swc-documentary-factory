"""
Fix f-string syntax error from previous patch.
Replace problematic double-quotes in f-strings.
"""
import shutil
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.pre_syntax_fix")

print("=" * 60)
print("FIX syntax errors in run.py")
print("=" * 60)

if not RUN_FILE.exists():
    print(f"XX Not found: {RUN_FILE}")
    exit(1)

if not BACKUP.exists():
    shutil.copy(RUN_FILE, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

with open(RUN_FILE, "r", encoding="utf-8") as f:
    content = f.read()

# Fix 1: (out or "")[-XXX:] inside f-strings
# Replace with single quotes
BEFORE = content
content = content.replace('(out or "")[-200:]', "(out or '')[-200:]")
content = content.replace('(out or "")[-300:]', "(out or '')[-300:]")
content = content.replace('(out or "")[-500:]', "(out or '')[-500:]")

# Any remaining double-double-quote patterns
import re
# Find f-strings with (xxx or "") pattern and replace
content = re.sub(r'\((\w+) or ""\)', r"(\1 or '')", content)

if content != BEFORE:
    print("OK Fixed f-string quotes")
else:
    print("WARN No changes (may already be fixed)")

# Write
with open(RUN_FILE, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

print()
print("VERIFICATION (compiling):")
import py_compile
try:
    py_compile.compile(str(RUN_FILE), doraise=True)
    print("OK Syntax valid")
except py_compile.PyCompileError as e:
    print(f"XX Still has syntax error: {e}")
    exit(1)
