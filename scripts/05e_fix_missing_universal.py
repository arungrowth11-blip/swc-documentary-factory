"""Retry downloads for any package shots still missing local media."""
import os
import json
import sys
import time
import requests
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit
from dotenv import load_dotenv

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_HELPERS.parent
sys.path.insert(0, str(FACTORY_HELPERS))
from cache import cached_query_json
from asset_matching import missing_media_shot_ids
from resilience import CircuitBreaker, call_with_retry
from utilities import log_api_call_from_env

load_dotenv(
    os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env")),
    override=True,
)

PIXABAY_KEY = os.getenv("PIXABAY_API_KEY")
APIFY_TOKEN = os.getenv("APIFY_TOKEN")

WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG")
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
elif TOPIC_SLUG:
    candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
else:
    raise ValueError("SWC_TOPIC_SLUG or SWC_PACKAGE_DIR is required")
if not candidates:
    raise FileNotFoundError(f"No package found for configured topic slug {TOPIC_SLUG!r}")
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[0]
output_dir = package_file.parent

VAULT_DIR = Path(os.environ.get("SWC_VAULT_DIR", str(REPO_ROOT / "vault"))) / "pixabay"

print("=" * 74)
print("🔧 RETRY MISSING SHOTS")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

# Build shot lookup and discover missing assets for this package.
shotlist = package.get("shotlist", [])
if not isinstance(shotlist, list) or any(not isinstance(shot, dict) for shot in shotlist):
    raise ValueError("Package shotlist must be an array of objects")
shot_lookup = {s.get("shot_id"): s for s in shotlist if s.get("shot_id")}
graphics_dir = output_dir / "graphics_output"


available_files = []
for base_dir in (VAULT_DIR, graphics_dir):
    if not base_dir.is_dir():
        continue
    for pattern in ("*.mp4", "*.mov", "*.mkv", "*.webm", "*.m4v", "*.png", "*.jpg", "*.jpeg"):
        available_files.extend(base_dir.rglob(pattern))
available_files = list(dict.fromkeys(available_files))
MISSING_IDS = missing_media_shot_ids(shot_lookup, available_files)


API_BREAKERS = {}


def request_with_retry(method, url, **kwargs):
    service = urlsplit(url).netloc
    breaker = API_BREAKERS.setdefault(service, CircuitBreaker())

    def log_retry(attempt, delay, response, error):
        cause = f"HTTP {response.status_code}" if response is not None else type(error).__name__
        print(f"WARN: {service} {cause}; retry {attempt}/5 in {delay:.1f}s")

    return call_with_retry(
        lambda: method(url, **kwargs),
        breaker,
        lambda response: response.status_code in {429, 500, 502, 503, 504},
        (requests.RequestException,),
        on_retry=log_retry,
    )


def search_pixabay(query):
    if not PIXABAY_KEY: return []
    try:
        r = request_with_retry(requests.get,
            "https://pixabay.com/api/videos/",
            params={"key": PIXABAY_KEY, "q": query, "per_page": 10, "video_type": "film"},
            timeout=20
        )
        payload = r.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("hits"), list):
            raise ValueError("Pixabay response has no hits array")
        results = []
        for h in payload["hits"]:
            videos = h.get("videos", {})
            best = None
            for size in ["large", "medium", "small"]:
                if size in videos and videos[size].get("url"):
                    best = videos[size]
                    break
            if not best: continue
            results.append({
                "source": "pixabay",
                "id": h.get("id"),
                "url": best["url"],
                "duration": h.get("duration", 0),
                "width": best.get("width", 1920),
                "height": best.get("height", 1080),
            })
        return results
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"ERROR: Pixabay search failed ({type(exc).__name__})")
        return []


def search_pexels_apify(query):
    if not APIFY_TOKEN: return []
    try:
        usage = log_api_call_from_env("pexels", "apify.pexels_search")
        if usage.get("warning"):
            print(f"WARN: Pexels daily usage is {usage['calls_today']}/{usage['daily_limit']}")
        actor_id = "memo23~pexels-scraper"
        url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
        headers = {"Authorization": f"Bearer {APIFY_TOKEN}"}
        payload = {"searchQuery": query, "mediaType": "videos", "maxItems": 6, "minWidth": 1280}
        r = request_with_retry(requests.post, url, json=payload, headers=headers, timeout=90)
        data = r.json()
        if not isinstance(data, list):
            raise ValueError("Pexels scraper response must be an array")
        results = []
        for item in data:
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
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"ERROR: Pexels search failed ({type(exc).__name__})")
        return []


def download(url, path):
    partial = path.with_name(path.name + ".partial")
    try:
        r = request_with_retry(requests.get, url, stream=True, timeout=90)
        with open(partial, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk: f.write(chunk)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise IOError("Downloaded clip is empty")
        partial.replace(path)
        return True
    except (requests.RequestException, OSError) as exc:
        print(f"ERROR: clip download failed ({type(exc).__name__})")
        if partial.exists():
            partial.unlink()
        return False


def mark_graphic_fallbacks(package, shot_lookup, missing_ids):
    """Mark exhausted clip lookups as narration-card graphics."""
    marked = []
    for shot_id in missing_ids:
        shot = shot_lookup.get(shot_id)
        if not isinstance(shot, dict):
            continue
        shot["source"] = "graphic"
        shot["graphic_type"] = "narration_card"
        shot["chart_data"] = {}
        shot["_fallback_reason"] = "Pixabay clip not found, generated narration_card"
        print(f"[FALLBACK] {shot_id}: no clip found -> narration_card")
        marked.append(shot_id)
    return marked


def detect_category(shot_id, shot):
    text = (shot_id + " " + str(shot.get("search_query_pixabay", ""))).lower()
    if any(k in text for k in ["city", "manhattan", "skyline", "urban", "building"]):
        return "city"
    if any(k in text for k in ["luxury", "mansion", "yacht", "jet", "car", "gold", "pool"]):
        return "luxury"
    if any(k in text for k in ["worker", "employee", "salary", "paystub", "tax"]):
        return "people"
    if any(k in text for k in ["office", "desk", "interior", "lawyer"]):
        return "interiors"
    if any(k in text for k in ["chart", "graph", "data"]):
        return "abstract"
    return "general"


downloaded = 0
failed = []

for idx, shot_id in enumerate(MISSING_IDS, 1):
    shot = shot_lookup.get(shot_id, {})

    # Get queries
    queries = [
        shot.get("search_query_pexels", ""),
        shot.get("search_query_pixabay", ""),
        shot.get("search_query_coverr", ""),
    ]
    # Add fallback simple query from ID
    if not any(queries):
        queries = [shot_id.lower().replace("_", " ")]

    print(f"[{idx}/{len(MISSING_IDS)}] {shot_id}")

    # Check if exists
    existing = list(VAULT_DIR.glob(f"**/{shot_id.lower()}*.mp4"))
    if existing:
        print(f"   ✅ Already exists: {existing[0].name}")
        downloaded += 1
        continue

    chosen = None

    # Try each query
    for q in queries:
        if not q: continue

        results = (
            cached_query_json("pexels", q, lambda: search_pexels_apify(q))
            or cached_query_json("pixabay", q, lambda: search_pixabay(q))
        )
        if not results:
            continue

        # Score
        for c in results:
            score = 0
            w = c.get("width", 0)
            if w >= 3840: score += 30
            elif w >= 1920: score += 20
            elif w >= 1280: score += 10
            dur = float(c.get("duration", 0) or 0)
            if 4 <= dur <= 10: score += 25
            elif dur > 0: score += 10
            c["score"] = score

        results.sort(key=lambda x: x["score"], reverse=True)
        best = results[0]

        # Save
        cat = detect_category(shot_id, shot)
        cat_dir = VAULT_DIR / cat
        cat_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{shot_id.lower()}_{best['source']}_{best['id']}.mp4"
        out_path = cat_dir / fname

        if download(best["url"], out_path):
            size_mb = out_path.stat().st_size / (1024 * 1024)
            print(f"   ✅ {fname} ({size_mb:.1f} MB)")
            chosen = out_path
            downloaded += 1
            break

    if not chosen:
        print(f"   ❌ Failed all queries")
        failed.append(shot_id)

    time.sleep(0.5)

# ============================================================
# REPORT
# ============================================================
print()
print("=" * 74)
print("🎉 FIX COMPLETE")
print("=" * 74)
print()
print(f"✅ Downloaded: {downloaded}/{len(MISSING_IDS)}")
print(f"❌ Failed:     {len(failed)}/{len(MISSING_IDS)}")

if failed:
    print()
    print("⚠️  Still missing:")
    for f in failed:
        print(f"   • {f}")
    fallback_ids = mark_graphic_fallbacks(package, shot_lookup, failed)
    if fallback_ids:
        tmp_package = package_file.with_name(package_file.name + ".tmp")
        with open(tmp_package, "w", encoding="utf-8", newline="\n") as f:
            json.dump(package, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp_package, package_file)
        print(f"   Saved {len(fallback_ids)} graphic fallback shots to documentary_package.json")

print()
print("🚀 Next: Run 06_build_mapping.py")
print()
