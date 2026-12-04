"""
Replace entire run_script function in run.py with binary-safe version.
"""
import re
import shutil
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.pre_func_replace")

print("=" * 60)
print("REPLACE run_script function")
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

# Find run_script function (from "def run_script" to next "def ")
pattern = r'def run_script\([^)]*\):(.*?)(?=\ndef )'
match = re.search(pattern, content, re.DOTALL)

if not match:
    print("XX run_script function not found")
    exit(1)

old_func = match.group(0)

NEW_FUNC = '''def run_script(script_name, topic_slug, timeout=1800):
    """Run a script with proper UTF-8 handling. Binary mode + manual decode."""
    script_path = SCRIPTS_DIR / script_name
    if not script_path.exists():
        return False, f"Script not found: {script_path}"

    env = os.environ.copy()
    env["SWC_TOPIC_SLUG"] = topic_slug
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    log(f"Running: {script_name}", "RUN")
    try:
        # Use Popen with binary mode - no text=True, no encoding=
        # We decode manually with errors="replace" to never crash
        proc = subprocess.Popen(
            [sys.executable, str(script_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(SCRIPTS_DIR)
        )
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return False, "TIMEOUT"

        # Decode manually - never raise, replace bad bytes
        stdout = stdout_bytes.decode("utf-8", errors="replace") if stdout_bytes else ""
        stderr = stderr_bytes.decode("utf-8", errors="replace") if stderr_bytes else ""
        output = stdout + "\\n" + stderr

        return proc.returncode == 0, output
    except Exception as e:
        return False, f"Exception: {type(e).__name__}: {str(e)[:200]}"
'''

content = content.replace(old_func, NEW_FUNC, 1)

# Also fix any None out[] slicing - search for problematic patterns
# Change: out[-200:]  to be None-safe
content = content.replace('out[-200:]', '(out or "")[-200:]')
content = content.replace('out[-300:]', '(out or "")[-300:]')
content = content.replace('out[-500:]', '(out or "")[-500:]')

# Write
with open(RUN_FILE, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

# Verify
with open(RUN_FILE, "r", encoding="utf-8") as f:
    v = f.read()

ok1 = "subprocess.Popen" in v
ok2 = 'decode("utf-8", errors="replace")' in v
ok3 = 'PYTHONIOENCODING' in v
ok4 = "text=True" not in v.split("def run_script")[1].split("def ")[0] if "def run_script" in v else False

print()
print("VERIFICATION:")
print(f"  {'OK' if ok1 else 'XX'} subprocess.Popen used")
print(f"  {'OK' if ok2 else 'XX'} Manual UTF-8 decode")
print(f"  {'OK' if ok3 else 'XX'} PYTHONIOENCODING env set")
print(f"  {'OK' if ok4 else 'XX'} No text=True in run_script")

if not (ok1 and ok2 and ok3):
    print()
    print("XX Not fully patched")
    exit(1)

print()
print("OK FUNCTION REPLACED")
