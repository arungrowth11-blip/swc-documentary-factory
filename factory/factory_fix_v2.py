"""
Factory v13 - Critical bugs fix (5 fixes).
Patches v13.py, shorts_v2.py, map_force.py, shorts_meta.py.
"""
import shutil
import py_compile
from pathlib import Path

FACTORY = Path("C:/SWC/factory")
SCRIPTS = Path("C:/SWC/scripts")

applied = []
failed = []


def clean_bytes(path):
    """Read file, strip corrupt bytes, return text."""
    with open(path, "rb") as f:
        raw = f.read()
    for b in [b"\xcd", b"\x15", b"\x1a", b"\x1A", b"\x00"]:
        raw = raw.replace(b, b"")
    return raw.decode("utf-8", errors="replace")


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


# ================================================================
# FIX 1+2: v13.py
# ================================================================
v13 = FACTORY / "v13.py"
if not v13.exists():
    print(f"XX v13.py not found: {v13}")
    exit(1)

if not (FACTORY / "v13.py.backup_fix2").exists():
    shutil.copy(v13, FACTORY / "v13.py.backup_fix2")

text = clean_bytes(v13)

# FIX 1: v5 -> v6
old1 = 'self.run_script("10b_final_assembly_v5.py", 3600)'
new1 = 'self.run_script("10b_v6_final.py", 3600)'
if old1 in text:
    text = text.replace(old1, new1, 1)
    applied.append("v13: v5 -> v6 assembly")
elif new1 in text:
    applied.append("v13: v6 already present")
else:
    failed.append("v13: v5 assembly pattern not found")

# FIX 2: shorts_v2 + shorts_meta in stage_7_9
old2 = 'for s in ["14_director_review.py", "16c_quick_thumbnail.py", "22_make_shorts.py"]:'
new2 = 'for s in ["14_director_review.py", "16c_quick_thumbnail.py", "shorts_v2.py", "shorts_meta.py"]:'
if old2 in text:
    text = text.replace(old2, new2, 1)
    applied.append("v13: shorts_v2 + shorts_meta")
elif 'shorts_v2.py' in text and 'shorts_meta.py' in text:
    applied.append("v13: shorts scripts already updated")
else:
    failed.append("v13: shorts list pattern not found")

# Ensure 'import os' present
if "import os" not in text:
    text = "import os\n" + text
    applied.append("v13: added import os")

write_text(v13, text)


# ================================================================
# FIX 3: shorts_v2.py - int timestamps
# ================================================================
sv2 = SCRIPTS / "shorts_v2.py"
if sv2.exists():
    if not (SCRIPTS / "shorts_v2.py.backup_int").exists():
        shutil.copy(sv2, SCRIPTS / "shorts_v2.py.backup_int")

    text2 = clean_bytes(sv2)

    # FIX 3a: float -> int for -ss
    old3 = '"-ss", str(s["start"]),'
    new3 = '"-ss", str(int(s["start"])),'
    if old3 in text2:
        text2 = text2.replace(old3, new3, 1)
        applied.append("shorts_v2: int timestamps")
    elif new3 in text2:
        applied.append("shorts_v2: int already present")
    else:
        failed.append("shorts_v2: -ss pattern not found")

    # FIX 3b: default slug
    old4 = 'TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "StepUpBasis")'
    new4 = 'TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "BuyBorrowDie")'
    if old4 in text2:
        text2 = text2.replace(old4, new4, 1)
        applied.append("shorts_v2: default slug BuyBorrowDie")

    write_text(sv2, text2)
else:
    failed.append("shorts_v2.py not found")


# ================================================================
# FIX 4: map_force.py - generic rewrite
# ================================================================
mf = SCRIPTS / "map_force.py"
if mf.exists():
    if not (SCRIPTS / "map_force.py.backup_generic").exists():
        shutil.copy(mf, SCRIPTS / "map_force.py.backup_generic")

if True:
    GENERIC_MAP = """\"\"\"
Generic mapping - works with SWC_TOPIC_SLUG env var.
No hardcoded folder paths.
\"\"\"
import os
import json
from pathlib import Path

WORKING = Path("C:/SWC/working")
VAULT = Path("C:/SWC/vault/pixabay")
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG")

if not TOPIC_SLUG:
    print("ERROR: SWC_TOPIC_SLUG env var not set")
    exit(1)

cands = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
if not cands:
    print(f"ERROR: No package for {TOPIC_SLUG}")
    exit(1)
cands.sort(key=lambda p: p.parent.name)
package_file = cands[0]
output_dir = package_file.parent
GRAPHICS_DIR = output_dir / "graphics_output"

print(f"Package: {output_dir.name}")
print(f"Slug: {TOPIC_SLUG}")

with open(package_file, encoding="utf-8") as f:
    package = json.load(f)

shotlist = package.get("shotlist", [])
print(f"Total shots: {len(shotlist)}")

all_files = []
if VAULT.exists():
    all_files.extend(VAULT.rglob("*.mp4"))
if GRAPHICS_DIR.exists():
    all_files.extend(GRAPHICS_DIR.glob("*.mp4"))
print(f"Total files: {len(all_files)}")

file_map = {}
for f in all_files:
    stem = f.stem.lower()
    for shot in shotlist:
        sid = shot.get("shot_id", "").lower()
        if sid and stem.startswith(sid):
            if sid in file_map:
                if f.stat().st_size > file_map[sid].stat().st_size:
                    file_map[sid] = f
            else:
                file_map[sid] = f
            break

mapping = {}
missing = []
for shot in shotlist:
    sid = shot.get("shot_id", "")
    if sid.lower() in file_map:
        mapping[sid] = str(file_map[sid.lower()])
    else:
        missing.append(sid)

print(f"Matched: {len(mapping)}/{len(shotlist)}")
print(f"Missing: {len(missing)}")
if missing:
    for m in missing[:10]:
        print(f"  - {m}")

with open(output_dir / "clips_mapping.json", "w", encoding="utf-8") as f:
    json.dump(mapping, f, indent=2, ensure_ascii=False)

print(f"OK Saved: {output_dir.name}/clips_mapping.json")
"""

        write_text(mf, GENERIC_MAP)
        applied.append("map_force.py: generic slug-based rewrite")
else:
    failed.append("map_force.py not found")


# ================================================================
# FIX 5: shorts_meta.py - avoid dead long_url default
# ================================================================
sm = SCRIPTS / "shorts_meta.py"
if sm.exists():
    if not (SCRIPTS / "shorts_meta.py.backup_url").exists():
        shutil.copy(sm, SCRIPTS / "shorts_meta.py.backup_url")

    text5 = clean_bytes(sm)

    # Change default long_url to channel (safer than dead video link)
    old5 = 'long_url = os.environ.get("SWC_LONG_URL", "https://youtu.be/OYt3-IGCqSY")'
    new5 = 'long_url = os.environ.get("SWC_LONG_URL", "https://www.youtube.com/channel/UCFs4GbJEQT2zGxOfkyLClOw")'
    if old5 in text5:
        text5 = text5.replace(old5, new5, 1)
        applied.append("shorts_meta: default long_url to channel")

    # Also change topic_slug default
    old6 = 'TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "StepUpBasis")'
    new6 = 'TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "BuyBorrowDie")'
    if old6 in text5:
        text5 = text5.replace(old6, new6, 1)
        applied.append("shorts_meta: default slug BuyBorrowDie")

    write_text(sm, text5)
else:
    failed.append("shorts_meta.py not found")


# ================================================================
# VERIFY SYNTAX
# ================================================================
print()
print("=" * 60)
print("FIXES APPLIED:")
for f in applied:
    print(f"  OK {f}")

if failed:
    print()
    print("FIXES FAILED:")
    for f in failed:
        print(f"  XX {f}")

print()
print("=" * 60)
print("SYNTAX CHECK:")
files_to_check = [v13, sv2, mf, sm]
all_ok = True
for p in files_to_check:
    if not p.exists():
        continue
    try:
        py_compile.compile(str(p), doraise=True)
        print(f"  OK {p.name}")
    except py_compile.PyCompileError as e:
        print(f"  XX {p.name}: {str(e)[:150]}")
        all_ok = False

print()
if all_ok and not failed:
    print("ALL FIXES APPLIED - Syntax valid")
    print()
    print("Next: python factory_fix_v2.py --verify")
else:
    print("Some fixes failed - report output")
