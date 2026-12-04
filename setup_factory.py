"""
═══════════════════════════════════════════════════════════════════════
SWC FACTORY v12 — AUTO-PATCHER
═══════════════════════════════════════════════════════════════════════
Fixes 14 scripts to support SWC_TOPIC_SLUG env var (per-video flexibility).
Backs up + verifies before patching. Fails loud if patterns mismatch.

USAGE:
  python setup_factory.py               # Patch all + setup folders
  python setup_factory.py --restore     # Restore from backup
  python setup_factory.py --verify      # Verify patches
═══════════════════════════════════════════════════════════════════════
"""
import os
import sys
import shutil
from pathlib import Path

SCRIPTS_DIR = Path("C:/SWC/scripts")
BACKUP_DIR = Path("C:/SWC/backup_2026_before_factory/scripts")
FACTORY_DIR = Path("C:/SWC/factory")

OLD_PATTERN = 'candidates = list(WORKING.glob("*BuyBorrowDie*/documentary_package.json"))'
NEW_PATTERN = (
    'TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "BuyBorrowDie")\n'
    'candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))'
)

# Scripts that use the standard pattern
STANDARD_SCRIPTS = [
    "01e_convert_ai_to_graphics.py",
    "02b_generate_english_voice.py",
    "05b_multi_source_downloader.py",
    "06_build_mapping.py",
    "07c_assemble_buyborrowdie.py",
    "08b_generate_graphics_universal.py",
    "10b_final_assembly.py",
    "13b_youtube_upload.py",
    "14_director_review.py",
    "16c_quick_thumbnail.py",
    "20b_srt_english.py",
    "21b_srt_hindi.py",
    "22_make_shorts.py",
]


def patch_standard(script_name):
    """Patch a script that uses the standard candidates pattern."""
    src = SCRIPTS_DIR / script_name
    if not src.exists():
        return False, "MISSING"

    with open(src, "r", encoding="utf-8") as f:
        content = f.read()

    if "SWC_TOPIC_SLUG" in content:
        return True, "ALREADY_PATCHED"

    if OLD_PATTERN not in content:
        return False, "PATTERN_NOT_FOUND"

    content = content.replace(OLD_PATTERN, NEW_PATTERN, 1)

    if "import os" not in content:
        content = "import os\n" + content

    with open(src, "w", encoding="utf-8") as f:
        f.write(content)

    return True, "PATCHED"


def patch_generate_script():
    """Special patch for 01_generate_script.py (TOPIC + folder name)."""
    src = SCRIPTS_DIR / "01_generate_script.py"
    if not src.exists():
        return False, "MISSING"

    with open(src, "r", encoding="utf-8") as f:
        content = f.read()

    if "SWC_TOPIC_SLUG" in content:
        return True, "ALREADY_PATCHED"

    # Patch 1: TOPIC from env
    old_topic = 'TOPIC = "How Billionaires Use Debt to Never Pay Tax (Buy, Borrow, Die)"'
    new_topic = 'TOPIC = os.environ.get("SWC_TOPIC", "How Billionaires Use Debt to Never Pay Tax (Buy, Borrow, Die)")'

    if old_topic not in content:
        return False, "TOPIC_PATTERN_NOT_FOUND"

    content = content.replace(old_topic, new_topic, 1)

    # Patch 2: Folder name from env
    old_folder = 'output_folder = Path(f"C:/SWC/working/{timestamp}_BuyBorrowDie")'
    new_folder = (
        'TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "BuyBorrowDie")\n'
        '    output_folder = Path(f"C:/SWC/working/{timestamp}_{TOPIC_SLUG}")'
    )

    if old_folder not in content:
        return False, "FOLDER_PATTERN_NOT_FOUND"

    content = content.replace(old_folder, new_folder, 1)

    if "import os" not in content:
        content = "import os\n" + content

    with open(src, "w", encoding="utf-8") as f:
        f.write(content)

    return True, "PATCHED"


def verify_all():
    """Verify all 14 scripts have env var support."""
    print("\n" + "=" * 70)
    print("VERIFICATION")
    print("=" * 70)

    all_scripts = STANDARD_SCRIPTS + ["01_generate_script.py"]
    ok_count = 0

    for name in all_scripts:
        src = SCRIPTS_DIR / name
        if not src.exists():
            print(f"❌ MISSING: {name}")
            continue

        with open(src, "r", encoding="utf-8") as f:
            content = f.read()

        if "SWC_TOPIC_SLUG" in content:
            print(f"✅ {name}")
            ok_count += 1
        else:
            print(f"❌ NOT PATCHED: {name}")

    print(f"\n{ok_count}/{len(all_scripts)} scripts patched correctly")
    return ok_count == len(all_scripts)


def restore():
    """Restore all scripts from backup."""
    if not BACKUP_DIR.exists():
        print(f"❌ Backup not found: {BACKUP_DIR}")
        return False

    print(f"Restoring from {BACKUP_DIR}...")
    count = 0
    for f in BACKUP_DIR.glob("*.py"):
        shutil.copy(f, SCRIPTS_DIR / f.name)
        count += 1

    print(f"✅ Restored {count} files")
    return True


def setup_folders():
    """Create factory folder structure."""
    for folder in [FACTORY_DIR, FACTORY_DIR / "stages", FACTORY_DIR / "logs", FACTORY_DIR / "archive"]:
        folder.mkdir(parents=True, exist_ok=True)
    print(f"✅ Factory folders: {FACTORY_DIR}")


def main():
    if "--restore" in sys.argv:
        restore()
        return

    if "--verify" in sys.argv:
        verify_all()
        return

    print("=" * 70)
    print("SWC FACTORY v12 — SETUP")
    print("=" * 70)
    print()

    # Verify backup
    if not BACKUP_DIR.exists() or len(list(BACKUP_DIR.glob("*.py"))) < 10:
        print(f"❌ BACKUP MISSING: {BACKUP_DIR}")
        print(f"   Run first: xcopy /E /I /Y C:\\SWC\\scripts {BACKUP_DIR}")
        sys.exit(1)

    backup_count = len(list(BACKUP_DIR.glob("*.py")))
    print(f"✅ Backup verified: {backup_count} scripts")
    print()

    # Setup folders
    setup_folders()
    print()

    # Patch standard scripts
    print("=" * 70)
    print("PATCHING SCRIPTS")
    print("=" * 70)
    print()

    results = {"patched": 0, "already": 0, "missing": 0, "failed": 0}
    failed_scripts = []

    for name in STANDARD_SCRIPTS:
        ok, msg = patch_standard(name)
        if ok:
            if msg == "PATCHED":
                print(f"✅ {name}: patched")
                results["patched"] += 1
            else:
                print(f"⏭️  {name}: already patched")
                results["already"] += 1
        elif msg == "MISSING":
            print(f"⚠️  {name}: FILE MISSING (skip)")
            results["missing"] += 1
        else:
            print(f"❌ {name}: {msg}")
            results["failed"] += 1
            failed_scripts.append(name)

    # Special patch for 01_generate_script.py
    ok, msg = patch_generate_script()
    if ok:
        if msg == "PATCHED":
            print(f"✅ 01_generate_script.py: patched (special)")
            results["patched"] += 1
        else:
            print(f"⏭️  01_generate_script.py: already patched")
            results["already"] += 1
    elif msg == "MISSING":
        print(f"⚠️  01_generate_script.py: FILE MISSING")
        results["missing"] += 1
    else:
        print(f"❌ 01_generate_script.py: {msg}")
        results["failed"] += 1
        failed_scripts.append("01_generate_script.py")

    print()
    print("=" * 70)
    print(f"RESULT: {results['patched']} patched, {results['already']} already, "
          f"{results['missing']} missing, {results['failed']} failed")
    print("=" * 70)

    if failed_scripts:
        print()
        print("⚠️  FAILED SCRIPTS (manual check needed):")
        for s in failed_scripts:
            print(f"   • {s}")

    # Verify
    print()
    verify_all()


if __name__ == "__main__":
    main()