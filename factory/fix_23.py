"""
Force-download 23 missing pixabay shots with unique filenames.
Ignores vault ID check (which caused false skip).
"""
import os
import json
import time
import requests
import shutil
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

load_dotenv("C:/SWC/config/.env", override=True)

PIXABAY_KEY = os.getenv("PIXABAY_API_KEY")
APIFY_TOKEN = os.getenv("APIFY_TOKEN")

WORKING = Path("C:/SWC/working")
VAULT = Path("C:/SWC/vault/pixabay")

# Find latest StepUpBasis package
candidates = list(WORKING.glob("*StepUpBasis*/documentary_package.json"))
if not candidates:
    print("XX StepUpBasis package not found")
    exit(1)
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
pkg_file = candidates[0]
out_dir = pkg_file.parent

print("=" * 70)
print("FORCE-DOWNLOAD 23 MISSING SHOTS")
print("=" * 70)
print(f"Package: {out_dir.name}")
print()

with open(pkg_file, "r", encoding="utf-8") as f:
    pkg = json.load(f)
with open(out_dir / "clips_mapping.json", "r", encoding="utf-8") as f:
    mapping = json.load(f)

shotlist = pkg.get("shotlist", [])
missing = [s for s in shotlist if s.get("shot_id") not in mapping]

print(f"Total shots: {len(shotlist)}")
print(f"Mapped: {len(mapping)}")
print(f"Missing: {len(missing)}")
print()


def search_pexels_apify(query, per_page=6):
    if not APIFY_TOKEN:
        return []
    try:
        actor_id = "memo23~pexels-scraper"
        url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
        headers = {"Authorization": f"Bearer {APIFY_TOKEN}"}
        payload = {
            "searchQuery": query,
            "mediaType": "videos",
            "maxItems": per_page,
            "minWidth": 1280,
        }
        r = requests.post(url, json=payload, headers=headers, timeout=90)
        results = []
        for item in r.json():
            vid_url = item.get("videoUrl") or item.get("downloadUrl")
            if vid_url:
                results.append({
                    "source": "pexels",
                    "id": item.get("id"),
                    "url": vid_url,
                    "duration": item.get("duration", 0),
                    "width": item.get("width", 1920),
                    "height": item.get("height", 1080),
                })
        return results
    except Exception as e:
        print(f"     pexels error: {str(e)[:80]}")
        return []


def search_pixabay(query, per_page=8):
    if not PIXABAY_KEY:
        return []
    try:
        r = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": PIXABAY_KEY, "q": query,
                    "per_page": per_page, "video_type": "film"},
            timeout=20
        )
        results = []
        for h in r.json().get("hits", []):
            videos = h.get("videos", {})
            best = None
            for size in ["large", "medium", "small"]:
                if size in videos and videos[size].get("url"):
                    best = videos[size]
                    break
            if not best:
                continue
            results.append({
                "source": "pixabay",
                "id": h.get("id"),
                "url": best["url"],
                "duration": h.get("duration", 0),
                "width": best.get("width", 1920),
                "height": best.get("height", 1080),
            })
        return results
    except Exception as e:
        print(f"     pixabay error: {str(e)[:80]}")
        return []


def detect_category(shot_id, shot):
    text = (shot_id + " " + str(shot.get("search_query_pixabay", ""))).lower()
    if any(k in text for k in ["city", "manhattan", "skyline", "urban", "building"]):
        return "city"
    if any(k in text for k in ["luxury", "mansion", "yacht", "jet", "gold", "wine", "premium"]):
        return "luxury"
    if any(k in text for k in ["worker", "employee", "salary", "paystub", "tax", "burden"]):
        return "people"
    if any(k in text for k in ["office", "desk", "interior", "lawyer", "meeting"]):
        return "interiors"
    if any(k in text for k in ["chart", "graph", "ticker", "stock", "real estate"]):
        return "abstract"
    return "general"


def download(url, path):
    try:
        r = requests.get(url, stream=True, timeout=90)
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        return True
    except (requests.RequestException, OSError, IOError, shutil.Error) as e:
        print(f"[fix_23] download failed: {e}")
        return False


success = 0
failed = []

for i, shot in enumerate(missing, 1):
    shot_id = shot.get("shot_id", f"missing_{i}")
    shot_lower = shot_id.lower()

    print(f"[{i}/{len(missing)}] {shot_id}")

    # Try multiple queries
    queries = [
        shot.get("search_query_pexels", ""),
        shot.get("search_query_pixabay", ""),
        shot.get("search_query_coverr", ""),
    ]
    queries = [q for q in queries if q]

    if not queries:
        # Fallback from shot_id
        q = shot_id.replace("_", " ").lower()
        for prefix in ["01 ", "02 ", "03 ", "04 ", "05 ",
                        "06 ", "07 ", "08 ", "09 ", "10 ",
                        "11 ", "12 ", "13 ", "14 ", "15 ",
                        "16 ", "17 ", "18 ", "19 ", "20 ",
                        "21 ", "22 ", "23 ", "24 ", "25 ",
                        "26 ", "27 ", "28 ", "29 ", "30 ",
                        "31 ", "32 ", "33 ", "34 ", "35 ",
                        "36 ", "37 ", "38 ", "39 ", "40 ",
                        "41 ", "42 ", "43 ", "44 ", "45 ",
                        "46 ", "47 ", "48 ", "49 ", "50 ",
                        "51 ", "52 ", "53 ", "54 ", "55 ",
                        "56 ", "57 ", "58 ", "59 ", "60 ",
                        "61 ", "62 ", "63 ", "64 ", "65 ",
                        "66 ", "67 ", "68 ", "69 ", "70 "]:
            if q.startswith(prefix):
                q = q[len(prefix):]
                break
        queries = [q]

    chosen = None
    for query in queries:
        if chosen:
            break
        print(f"   query: '{query}'")

        results = search_pexels_apify(query) or search_pixabay(query)
        if not results:
            continue

        # Score and sort
        for c in results:
            score = 0
            w = c.get("width", 0)
            if w >= 3840:
                score += 30
            elif w >= 1920:
                score += 20
            elif w >= 1280:
                score += 10
            dur = float(c.get("duration", 0) or 0)
            if 4 <= dur <= 10:
                score += 25
            elif dur > 0:
                score += 10
            c["score"] = score

        results.sort(key=lambda x: x["score"], reverse=True)
        best = results[0]

        # Save with unique shot_id prefix
        cat = detect_category(shot_id, shot)
        cat_dir = VAULT / cat
        cat_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{shot_lower}_{best['source']}_{best['id']}.mp4"
        out_path = cat_dir / fname

        print(f"   -> {best['source']} ({best['width']}x{best['height']}, {best['duration']}s)")

        if download(best["url"], out_path):
            size_mb = out_path.stat().st_size / (1024 * 1024)
            print(f"   OK {fname} ({size_mb:.1f} MB)")
            chosen = out_path
            success += 1
        else:
            print(f"   XX download failed")

    if not chosen:
        print(f"   XX no clip found after all queries")
        failed.append(shot_id)

    print()
    time.sleep(0.4)

# Summary
print()
print("=" * 70)
print("DOWNLOAD COMPLETE")
print("=" * 70)
print(f"OK Downloaded: {success}/{len(missing)}")
print(f"XX Failed: {len(failed)}/{len(missing)}")

if failed:
    print()
    print("Failed shots:")
    for f in failed:
        print(f"  - {f}")

print()
print("Next: python C:\\SWC\\scripts\\06_build_mapping.py")
