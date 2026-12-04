"""
One-line patch: run.py uses v5 assembly instead of v3.
Backs up run.py before patch.
"""
import shutil
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.v12_backup")

OLD = 'run_script("10b_final_assembly.py"'
NEW = 'run_script("10b_final_assembly_v5.py"'

print("=" * 60)
print("PATCH run.py - use v5 assembly")
print("=" * 60)

if not RUN_FILE.exists():
    print(f"XX Not found: {RUN_FILE}")
    exit(1)

if not BACKUP.exists():
    shutil.copy(RUN_FILE, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

with open(RUN_FILE, "r", encoding="utf-8") as f:
    content = f.read()

if NEW in content:
    print("OK Already patched to v5 - nothing to do")
    exit(0)

if OLD not in content:
    print(f"XX Pattern not found")
    print("Looking for v3 references:")
    for i, line in enumerate(content.split("\n"), 1):
        if "10b_final_assembly" in line:
            print(f"   Line {i}: {line.strip()[:100]}")
    exit(1)

content = content.replace(OLD, NEW, 1)

with open(RUN_FILE, "w", encoding="utf-8") as f:
    f.write(content)

# Verify
with open(RUN_FILE, "r", encoding="utf-8") as f:
    if NEW in f.read():
        print("OK Patched: run.py now uses 10b_final_assembly_v5.py")
    else:
        print("XX Verification failed")
        exit(1)
