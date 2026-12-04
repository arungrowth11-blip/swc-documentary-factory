"""
Delete ALL StepUpBasis folders EXCEPT the one with correct topic.
Keep only: folder that has "Step-Up Basis" in topic AND valid script.
"""
import json
import shutil
from pathlib import Path

WORKING = Path("C:/SWC/working")
folders = list(WORKING.glob("*StepUpBasis*"))

print("=" * 60)
print("CLEANUP StepUpBasis folders")
print("=" * 60)
print(f"Found: {len(folders)} folders")
print()

keep_folder = None
delete_list = []

for folder in folders:
    if not folder.is_dir():
        continue
    pkg_file = folder / "documentary_package.json"
    if not pkg_file.exists():
        print(f"[EMPTY] {folder.name} - no package, deleting")
        delete_list.append(folder)
        continue

    try:
        with open(pkg_file, "r", encoding="utf-8") as f:
            pkg = json.load(f)
        topic = pkg.get("topic", "")
        shots = len(pkg.get("shotlist", []))
        words = len(pkg.get("script", {}).get("full_text", "").split())

        # Correct topic check
        is_correct = "step-up" in topic.lower() or "step up" in topic.lower()

        if is_correct:
            print(f"[KEEP]   {folder.name}")
            print(f"         Topic: {topic[:60]}")
            print(f"         Shots: {shots}, Words: {words}")
            if keep_folder is None or shots > len(json.load(open(keep_folder / 'documentary_package.json', encoding='utf-8')).get('shotlist', [])):
                keep_folder = folder
        else:
            print(f"[WRONG]  {folder.name}")
            print(f"         Topic: {topic[:60]} (WRONG)")
            print(f"         Shots: {shots}, Words: {words}")
            delete_list.append(folder)
    except Exception as e:
        print(f"[ERROR]  {folder.name}: {e}")
        delete_list.append(folder)

print()
print("=" * 60)
print(f"KEEP: {keep_folder.name if keep_folder else 'NONE'}")
print(f"DELETE: {len(delete_list)} folders")
print()

if not keep_folder:
    print("XX No correct folder found!")
    print("XX Need to regenerate script with strict topic")
    exit(1)

if len(delete_list) == 0:
    print("OK No cleanup needed")
    exit(0)

# Delete wrong folders
for folder in delete_list:
    try:
        shutil.rmtree(folder)
        print(f"[OK] Deleted: {folder.name}")
    except Exception as e:
        print(f"[XX] Failed: {folder.name}: {e}")

print()
print("=" * 60)
print(f"KEPT: {keep_folder.name}")
print(f"Path: {keep_folder}")
print("=" * 60)
