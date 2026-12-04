import os
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
VAULT = Path(os.environ.get("SWC_VAULT_DIR", str(REPO_ROOT / "vault"))) / "pixabay"
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG")

if not TOPIC_SLUG:
    print("ERROR: SWC_TOPIC_SLUG env var not set")
    exit(1)

cands = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    cands = [Path(package_override) / "documentary_package.json"]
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

if missing:
    print(f"   [CLIPS-WARN] {len(missing)} shots still missing clips; triggering graphic fallback")
    with open(output_dir / ".clips_incomplete.json", "w", encoding="utf-8") as f:
        json.dump({"missing": missing}, f, indent=2, ensure_ascii=False)
    sys.exit(0)
marker = output_dir / ".clips_incomplete.json"
if marker.exists():
    marker.unlink()
