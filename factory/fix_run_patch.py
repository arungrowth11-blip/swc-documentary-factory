"""
Binary-safe patch: strip corrupt bytes + apply v5 patch to run.py.
"""
import shutil
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.v12_backup")

print("=" * 60)
print("BINARY-SAFE PATCH: run.py -> v5")
print("=" * 60)

if not RUN_FILE.exists():
    print(f"XX Not found: {RUN_FILE}")
    exit(1)

# Backup
if not BACKUP.exists():
    shutil.copy(RUN_FILE, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

# Read binary
with open(RUN_FILE, "rb") as f:
    raw = f.read()

print(f"Original: {len(raw)} bytes")

# Strip corrupt control bytes
BEFORE = len(raw)
raw = raw.replace(b"\xcd", b"").replace(b"\xcd", b"")
raw = raw.replace(b"\x15", b"").replace(b"\x1a", b"").replace(b"\x1A", b"")
raw = raw.replace(b"\x00", b"").replace(b"\x0c", b"")  # extra control chars
AFTER = len(raw)
print(f"Stripped: {BEFORE - AFTER} corrupt bytes")

# Try decode
try:
    content = raw.decode("utf-8")
    print("Decode: OK (utf-8)")
except UnicodeDecodeError as e:
    print(f"UTF-8 still fails at pos {e.start}: byte {raw[e.start]:02x}")
    print("Trying latin-1 fallback...")
    content = raw.decode("latin-1", errors="replace")
    print("Decode: OK (latin-1 fallback)")

# Check if already patched
if "10b_final_assembly_v5.py" in content:
    print("OK Already uses v5")
    exit(0)

# Patch
OLD = 'run_script("10b_final_assembly.py"'
NEW = 'run_script("10b_final_assembly_v5.py"'

if OLD not in content:
    print("XX v3 pattern not found. Lines with '10b_final':")
    for i, line in enumerate(content.split("\n"), 1):
        if "10b_final" in line:
            print(f"   Line {i}: {line.strip()[:120]}")
    exit(1)

content = content.replace(OLD, NEW, 1)
print("OK Patched: v3 -> v5")

# Write back as clean UTF-8
with open(RUN_FILE, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

# Verify
with open(RUN_FILE, "rb") as f:
    verify = f.read()
try:
    vcontent = verify.decode("utf-8")
    print("OK File now clean UTF-8")
    if "10b_final_assembly_v5.py" in vcontent:
        print("OK Verification: v5 in file")
    else:
        print("XX v5 not found after write")
        exit(1)
except UnicodeDecodeError:
    print("XX File still not valid UTF-8")
    exit(1)
