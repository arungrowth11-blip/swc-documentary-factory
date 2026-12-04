"""
Fix: SWC_TOPIC env var not passed to subprocess.
Sets os.environ at main() entry so all children inherit it.
"""
import shutil
from pathlib import Path

RUN_FILE = Path("C:/SWC/factory/run.py")
BACKUP = Path("C:/SWC/factory/run.py.pre_topic_fix")

print("=" * 60)
print("FIX: SWC_TOPIC env var")
print("=" * 60)

if not RUN_FILE.exists():
    print(f"XX Not found: {RUN_FILE}")
    exit(1)

if not BACKUP.exists():
    shutil.copy(RUN_FILE, BACKUP)
    print(f"OK Backup: {BACKUP.name}")

with open(RUN_FILE, "r", encoding="utf-8") as f:
    content = f.read()

# FIX 1: In run_script function, add topic parameter
OLD_RUN_SCRIPT = '''def run_script(script_name, topic_slug, timeout=1800):
    """Run a script with proper UTF-8 handling. Binary mode + manual decode."""'''

NEW_RUN_SCRIPT = '''def run_script(script_name, topic_slug, topic=None, timeout=1800):
    """Run a script with proper UTF-8 handling. Binary mode + manual decode."""'''

if OLD_RUN_SCRIPT in content:
    content = content.replace(OLD_RUN_SCRIPT, NEW_RUN_SCRIPT, 1)
    print("OK 1. Added topic param to run_script")
elif "def run_script(script_name, topic_slug, topic=None, timeout=1800):" in content:
    print("OK 1. topic param already present")
else:
    print("XX run_script signature not found")

# FIX 2: Add SWC_TOPIC to env dict
OLD_ENV = '''    env = os.environ.copy()
    env["SWC_TOPIC_SLUG"] = topic_slug
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"'''

NEW_ENV = '''    env = os.environ.copy()
    env["SWC_TOPIC_SLUG"] = topic_slug
    if topic:
        env["SWC_TOPIC"] = topic
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"'''

if OLD_ENV in content:
    content = content.replace(OLD_ENV, NEW_ENV, 1)
    print("OK 2. Added SWC_TOPIC env var")
elif 'env["SWC_TOPIC"]' in content:
    print("OK 2. SWC_TOPIC already set")
else:
    print("XX env dict pattern not found")

# FIX 3: In stage_01_script call, pass topic
OLD_CALL = 'ok, out = run_script("01_generate_script.py", topic_slug, timeout=900)'
NEW_CALL = 'ok, out = run_script("01_generate_script.py", topic_slug, topic=config["video"]["topic"], timeout=900)'

if OLD_CALL in content:
    content = content.replace(OLD_CALL, NEW_CALL, 1)
    print("OK 3. stage_01_script passes topic to run_script")
elif 'topic=config["video"]["topic"]' in content:
    print("OK 3. Already passing topic")
else:
    print("XX stage_01_script call not found")

# FIX 4: Set env in main() for extra safety (all stages inherit)
OLD_MAIN = '''    topic_slug = config["video"]["topic_slug"]
    topic = config["video"]["topic"]'''

NEW_MAIN = '''    topic_slug = config["video"]["topic_slug"]
    topic = config["video"]["topic"]
    
    # CRITICAL: Set env vars globally so all child processes inherit
    os.environ["SWC_TOPIC"] = topic
    os.environ["SWC_TOPIC_SLUG"] = topic_slug'''

if OLD_MAIN in content:
    content = content.replace(OLD_MAIN, NEW_MAIN, 1)
    print("OK 4. main() sets env globally")
elif 'os.environ["SWC_TOPIC"] = topic' in content:
    print("OK 4. main() already sets env")
else:
    print("WARN 4. main() pattern not found (optional fix)")

# Write
with open(RUN_FILE, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

# Verify compile
import py_compile
try:
    py_compile.compile(str(RUN_FILE), doraise=True)
    print()
    print("OK Syntax valid")
except py_compile.PyCompileError as e:
    print(f"XX Syntax error: {e}")
    exit(1)

# Verify content
with open(RUN_FILE, "r", encoding="utf-8") as f:
    v = f.read()

ok = 'env["SWC_TOPIC"]' in v and 'os.environ["SWC_TOPIC"]' in v
print()
print(f"{'OK' if ok else 'XX'} SWC_TOPIC now set in env + os.environ")
