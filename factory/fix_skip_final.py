"""
Manually insert SKIP logic into stage_01_script.
Handles various existing formats.
"""
import shutil
from pathlib import Path
import py_compile

RUN = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.pre_skip_final")

if not BACKUP.exists():
    shutil.copy(RUN, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

with open(RUN, "rb") as f:
    raw = f.read()

# Clean corrupt bytes
for b in [b"\xcd", b"\x15", b"\x1a", b"\x1A", b"\x00"]:
    raw = raw.replace(b, b"")

content = raw.decode("utf-8", errors="replace")

if "SKIP Stage 1" in content:
    print("OK Already patched")
    exit(0)

# Find the def stage_01_script line and next line
lines = content.split("\n")
new_lines = []
inserted = False

for i, line in enumerate(lines):
    new_lines.append(line)
    # After the def line + docstring (first few lines), insert skip
    if "def stage_01_script(config, topic_slug):" in line:
        # Find where to insert (skip docstring, insert before "for attempt" or "log(")
        pass

# Simpler: find exact insertion point
target = "def stage_01_script(config, topic_slug):"
idx = content.find(target)
if idx == -1:
    print("XX def stage_01_script not found")
    exit(1)

# Find next blank line after def line
line_end = content.find("\n", idx)
insert_pos = line_end + 1

# Skip existing blank lines / docstrings
SKIP_CODE = '''    # SKIP if valid package exists (preserve expanded shotlist)
    _existing = find_current_folder(topic_slug)
    if _existing:
        _pkg_file = _existing / "documentary_package.json"
        if _pkg_file.exists():
            try:
                with open(_pkg_file, "r", encoding="utf-8") as _f:
                    _p = json.load(_f)
                _shots = len(_p.get("shotlist", []))
                _wc = len(_p.get("script", {}).get("full_text", "").split())
                if _shots >= 60 and _wc >= 1400:
                    log(f"SKIP Stage 1: {_shots} shots, {_wc} words -- using existing", "OK")
                    log(f"Folder: {_existing.name}", "OK")
                    return True, _existing
                else:
                    log(f"Package incomplete ({_shots} shots, {_wc} words) -- regenerating", "WARN")
            except Exception as _e:
                log(f"Package read error: {_e}", "WARN")

'''

content = content[:insert_pos] + SKIP_CODE + content[insert_pos:]

with open(RUN, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

try:
    py_compile.compile(str(RUN), doraise=True)
    print("OK Patched + syntax valid")
except py_compile.PyCompileError as e:
    print(f"XX Syntax error: {e}")
    # Restore backup
    shutil.copy(BACKUP, RUN)
    print("Restored from backup")
    exit(1)

# Verify
with open(RUN, encoding="utf-8") as f:
    v = f.read()
print(f"Skip present: {'SKIP Stage 1' in v}")
