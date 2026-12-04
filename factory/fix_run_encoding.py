"""
Fix run.py - child process UTF-8 encoding.
"""
import shutil
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.pre_encoding_fix")

print("=" * 60)
print("FIX run.py - UTF-8 subprocess encoding")
print("=" * 60)

if not RUN_FILE.exists():
    print(f"XX Not found: {RUN_FILE}")
    exit(1)

if not BACKUP.exists():
    shutil.copy(RUN_FILE, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

with open(RUN_FILE, "rb") as f:
    content = f.read().decode("utf-8", errors="replace")

if "PYTHONIOENCODING" in content:
    print("OK Already fixed - nothing to do")
    exit(0)

OLD = '''    env = os.environ.copy()
    env["SWC_TOPIC_SLUG"] = topic_slug

    log(f"Running: {script_name}", "RUN")
    try:
        result = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True, text=True, timeout=timeout,
            env=env, cwd=str(SCRIPTS_DIR)
        )'''

NEW = '''    env = os.environ.copy()
    env["SWC_TOPIC_SLUG"] = topic_slug
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    log(f"Running: {script_name}", "RUN")
    try:
        result = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env, cwd=str(SCRIPTS_DIR)
        )'''

if OLD not in content:
    print("XX Old pattern not found. Lines with subprocess.run:")
    for i, line in enumerate(content.split("\n"), 1):
        if "subprocess.run" in line or "capture_output" in line or "text=True" in line:
            print(f"   {i}: {line.strip()[:120]}")
    exit(1)

content = content.replace(OLD, NEW, 1)

with open(RUN_FILE, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

with open(RUN_FILE, "r", encoding="utf-8") as f:
    v = f.read()
    ok = "PYTHONIOENCODING" in v and "PYTHONUTF8" in v and 'encoding="utf-8"' in v
    print(f"{'OK' if ok else 'XX'} Verification: env vars + encoding={'yes' if ok else 'no'}")
    if not ok:
        exit(1)

print("OK PATCHED")
