
# --- PIXAMEDIA FALLBACK ---
def _search_pixamedia(query, orientation="landscape"):
    """Search PIXAMEDIA_API_URL; expect a list of videos/results with direct URLs."""
    import re
    import requests

    from pathlib import Path
    from urllib.parse import urlsplit

    if not PIXAMEDIA_API_KEY:
        print("   WARN: PIXAMEDIA_API_KEY is not set; skipping PixaMedia.")
        return None
    if not PIXAMEDIA_API_URL:
        print("   WARN: PIXAMEDIA_API_URL is not set; skipping PixaMedia.")
        return None
    query = str(query or "").strip()
    if not query:
        return []

    try:
        print(f"   [PixaMedia] Searching for: {query}")
        response = request_with_retry(
            requests.get,
            PIXAMEDIA_API_URL,
            params={
                "query": query,
                "orientation": orientation,
                "per_page": 8,
            },
            headers={
                "Authorization": f"Bearer {PIXAMEDIA_API_KEY}",
                "Accept": "application/json",
            },
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict):
            videos = payload.get("videos")
            if videos is None:
                videos = payload.get("results", payload.get("data"))
            if isinstance(videos, dict):
                videos = videos.get("videos") or videos.get("results")
        else:
            videos = payload
        if not isinstance(videos, list):
            raise ValueError("PixaMedia response must contain a videos/results array")

        results = []
        for index, video in enumerate(videos, 1):
            if not isinstance(video, dict):
                continue
            video_url = (
                video.get("url")
                or video.get("video_url")
                or video.get("videoUrl")
            )
            if not isinstance(video_url, str) or not video_url.strip():
                continue
            parsed_url = urlsplit(video_url)
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                continue
            raw_id = (
                video.get("id")
                or video.get("video_id")
                or video.get("videoId")
                or Path(parsed_url.path).stem
                or f"result_{index}"
            )
            clip_id = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw_id))
            results.append({
                "source": "pixamedia",
                "id": clip_id[:80] or f"result_{index}",
                "url": video_url,
                "duration": video.get("duration", 0),
                "width": video.get("width", 1920),
                "height": video.get("height", 1080),
            })
        return results
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"   WARN: PixaMedia search failed ({type(exc).__name__}): {exc}")
        return []
# --------------------------
"""
Multi-Source Clip Downloader
For each "pixabay" shot, tries Pixabay + Coverr + Pexels, scores, downloads best.
"""
import os
import json
import time
import requests
import sys
from pathlib import Path
from datetime import datetime
from urllib.parse import urlsplit
from dotenv import load_dotenv

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_HELPERS.parent
sys.path.insert(0, str(FACTORY_HELPERS))
from cache import cached_query_json
from resilience import CircuitBreaker, call_with_retry
from utilities import log_api_call_from_env

load_dotenv(
    os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env")),
    override=True,
)

PIXABAY_KEY = os.getenv("PIXABAY_API_KEY")
COVERR_KEY = os.getenv("COVERR_API_KEY")
APIFY_TOKEN = os.getenv("APIFY_TOKEN")
PIXAMEDIA_API_KEY = os.getenv("PIXAMEDIA_API_KEY", "").strip()
PIXAMEDIA_API_URL = os.getenv("PIXAMEDIA_API_URL", "").strip()

WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
VAULT_DIR = Path(os.environ.get("SWC_VAULT_DIR", str(REPO_ROOT / "vault"))) / "pixabay"
INDEX_FILE = Path(
    os.environ.get("SWC_VAULT_INDEX", str(REPO_ROOT / "vault_index"))
) / "pixabay_index.json"

TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
if not candidates:
    print("❌ DYNAMIC_TOPIC_FOLDER package not found")
    sys.exit(1)

package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("📥 MULTI-SOURCE CLIP DOWNLOADER")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print(f"✅ Pixabay: {'Yes' if PIXABAY_KEY else 'No'}")
print(f"✅ Coverr:  {'Yes' if COVERR_KEY else 'No'}")
print(f"✅ Apify:   {'Yes' if APIFY_TOKEN else 'No'}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

shotlist = package.get("shotlist", [])
stock_shots = [s for s in shotlist if s.get("source") == "pixabay"]

print(f"🎬 Total shots: {len(shotlist)}")
print(f"📥 Stock shots: {len(stock_shots)}")
print()

def score_clip(clip, target_dur):
    score = 0
    try:
        w = int(clip.get("width", 0) or 0)
    except (TypeError, ValueError) as exc:
        print(f"   WARN: invalid clip width ({exc}); using zero")
        w = 0
    try:
        h = int(clip.get("height", 0) or 0)
    except (TypeError, ValueError) as exc:
        print(f"   WARN: invalid clip height ({exc}); using zero")
        h = 0
    try:
        target_dur = float(target_dur) if target_dur else 0
    except (TypeError, ValueError) as exc:
        print(f"   WARN: invalid target duration ({exc}); using zero")
        target_dur = 0

    if w >= 3840: score += 30
    elif w >= 2560: score += 24
    elif w >= 1920: score += 20
    elif w >= 1280: score += 12
    else: score += 5

    try:
        dur = float(clip.get("duration", 0) or 0)
    except (TypeError, ValueError) as exc:
        print(f"   WARN: invalid clip duration ({exc}); using zero")
        dur = 0
    if dur > 0 and target_dur > 0:
        diff = abs(dur - target_dur)
        if diff <= 2: score += 25
        elif diff <= 5: score += 18
        elif diff <= 10: score += 10
        else: score += 3
    else:
        score += 8

    source_bonus = {
        "coverr": 20,
        "pexels": 18,
        "pixabay": 15,
        "mixkit": 16,
        "pixamedia": 12,
    }
    score += source_bonus.get(clip.get("source", ""), 5)

    if w > h: score += 15
    elif w == h: score += 5

    clip["score"] = score
    return score

API_BREAKERS = {}


def request_with_retry(method, url, **kwargs):
    service = urlsplit(url).netloc
    breaker = API_BREAKERS.setdefault(service, CircuitBreaker())

    def log_retry(attempt, delay, response, error):
        cause = f"HTTP {response.status_code}" if response is not None else type(error).__name__
        print(f"   WARN: {service} {cause}; retry {attempt}/5 in {delay:.1f}s")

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
            params={"key": PIXABAY_KEY, "q": query, "per_page": 8, "video_type": "film"},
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
                "source": "pixabay", "id": h.get("id"), "url": best["url"],
                "duration": h.get("duration", 0),
                "width": best.get("width", 1920), "height": best.get("height", 1080)
            })
        return results
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"   ERROR: Pixabay search failed ({type(exc).__name__})")
        return []

def search_coverr(query):
    if not COVERR_KEY: return []
    try:
        r = request_with_retry(requests.get,
            "https://api.coverr.co/videos",
            params={"query": query, "page_size": 8, "urls": "true"},
            headers={"Authorization": f"Bearer {COVERR_KEY}"},
            timeout=20
        )
        payload = r.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("hits"), list):
            raise ValueError("Coverr response has no hits array")
        results = []
        for h in payload["hits"]:
            urls = h.get("urls", {})
            mp4 = urls.get("mp4_download") or urls.get("mp4")
            if not mp4: continue
            results.append({
                "source": "coverr", "id": h.get("id"), "url": mp4,
                "duration": h.get("duration", 0),
                "width": h.get("max_width", 1920), "height": h.get("max_height", 1080)
            })
        return results
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"   ERROR: Coverr search failed ({type(exc).__name__})")
        return []

def search_pexels_apify(query):
    if not APIFY_TOKEN: return []
    try:
        usage = log_api_call_from_env("pexels", "apify.pexels_search")
        if usage.get("warning"):
            print(f"   WARN: Pexels daily usage is {usage['calls_today']}/{usage['daily_limit']}")
        actor_id = "memo23~pexels-scraper"
        url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
        headers = {"Authorization": f"Bearer {APIFY_TOKEN}"}
        payload = {"searchQuery": query, "mediaType": "videos", "maxItems": 5, "minWidth": 1280}
        r = request_with_retry(requests.post, url, json=payload, headers=headers, timeout=90)
        data = r.json()
        if not isinstance(data, list):
            raise ValueError("Pexels scraper response must be an array")
        results = []
        for item in data:
            vid_url = item.get("videoUrl") or item.get("downloadUrl")
            if vid_url:
                results.append({
                    "source": "pexels", "id": item.get("id"), "url": vid_url,
                    "duration": item.get("duration", 0),
                    "width": item.get("width", 1920), "height": item.get("height", 1080)
                })
        return results
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"   ERROR: Pexels search failed ({type(exc).__name__})")
        return []

def download_clip(url, output_path):
    partial = output_path.with_name(output_path.name + ".partial")
    try:
        r = request_with_retry(requests.get, url, stream=True, timeout=90)
        with open(partial, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                if chunk: f.write(chunk)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise IOError("Downloaded clip is empty")
        partial.replace(output_path)
        return True
    except (requests.RequestException, OSError) as exc:
        print(f"   ERROR: clip download failed ({type(exc).__name__})")
        if partial.exists():
            partial.unlink()
        return False

try:
    if INDEX_FILE.exists():
        with open(INDEX_FILE, "r", encoding="utf-8-sig") as f:
            index = json.load(f)
    else:
        index = {"clips": []}
    if not isinstance(index, dict) or not isinstance(index.get("clips"), list):
        raise ValueError("Expected a JSON object with a clips array")
except (OSError, json.JSONDecodeError, UnicodeError, ValueError) as exc:
    print(f"ERROR: Cannot read clip index {INDEX_FILE}: {exc}")
    sys.exit(1)

indexed_ids = {
    clip.get("clip_id") for clip in index["clips"] if isinstance(clip, dict)
}
stats = {"downloaded": 0, "existing": 0, "failed": 0}

for i, shot in enumerate(stock_shots, 1):
    shot_id = shot.get("shot_id", f"shot_{i}")
    duration = shot.get("duration", 6)

    # The imageable metaphor is the most relevant search concept; narration is
    # deliberately excluded from Pixabay query construction.
    q_pixabay = (
        str(shot.get("visual_metaphor") or "").strip()
        or str(shot.get("search_query_pixabay") or "").strip()
    )
    q_coverr = shot.get("search_query_coverr") or ""
    q_pexels = shot.get("search_query_pexels") or ""

    print(f"[{i}/{len(stock_shots)}] {shot_id} ({duration}s)")

    safe_id = shot_id.lower().replace(" ", "_")
    category = "general"
    sid_lower = shot_id.lower()
    if any(k in sid_lower for k in ["city", "manhattan", "urban", "building"]):
        category = "city"
    elif any(k in sid_lower for k in ["luxury", "yacht", "jet", "mansion", "gold"]):
        category = "luxury"
    elif any(k in sid_lower for k in ["money", "cash", "coin", "stock", "chart"]):
        category = "luxury"
    elif any(k in sid_lower for k in ["people", "person", "hand", "face", "man"]):
        category = "people"
    elif any(k in sid_lower for k in ["office", "interior", "room", "desk", "boardroom"]):
        category = "interiors"
    elif any(k in sid_lower for k in ["nature", "sky", "sunset", "ocean"]):
        category = "nature"

    existing = list(VAULT_DIR.glob(f"**/{safe_id}*.mp4"))
    if existing:
        print(f"   ⏭️  Already exists")
        stats["existing"] += 1
        continue

    all_results = []
    if q_coverr:
        all_results.extend(cached_query_json("coverr", q_coverr, lambda: search_coverr(q_coverr)))
    if q_pixabay:
        all_results.extend(cached_query_json("pixabay", q_pixabay, lambda: search_pixabay(q_pixabay)))
    if q_pexels:
        all_results.extend(cached_query_json("pexels", q_pexels, lambda: search_pexels_apify(q_pexels)))
    if not all_results:
        q_pixamedia = q_pexels or q_pixabay
        if q_pixamedia:
            pixamedia_results = cached_query_json(
                "pixamedia",
                q_pixamedia,
                lambda: _search_pixamedia(
                    q_pixamedia,
                    orientation=str(shot.get("orientation") or "landscape"),
                ) or [],
            )
            all_results.extend(pixamedia_results)

    if not all_results:
        print(f"   ❌ No clips found")
        stats["failed"] += 1
        continue

    for c in all_results:
        score_clip(c, duration)
    all_results.sort(key=lambda c: c["score"], reverse=True)
    best = all_results[0]

    print(f"   🏆 {best['source']} ({best['score']}pts, {best['width']}x{best['height']}, {best['duration']}s)")

    if f"{best['source']}_{best['id']}" in indexed_ids:
        print(f"   ⏭️  ID in vault")
        stats["existing"] += 1
        continue

    cat_dir = VAULT_DIR / category
    cat_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{safe_id}_{best['source']}_{best['id']}.mp4"
    out_path = cat_dir / fname

    print(f"   ⏳ Downloading...")
    if download_clip(best["url"], out_path):
        size_mb = out_path.stat().st_size / (1024 * 1024)
        print(f"   ✅ {size_mb:.1f} MB")
        index["clips"].append({
            "clip_id": f"{best['source']}_{best['id']}",
            "source": best["source"],
            "filename": str(out_path.relative_to(VAULT_DIR)),
            "shot_id": shot_id,
            "duration": best["duration"],
            "resolution": f"{best['width']}x{best['height']}",
            "score": best["score"],
            "download_date": datetime.now().isoformat()
        })
        indexed_ids.add(f"{best['source']}_{best['id']}")
        stats["downloaded"] += 1
    else:
        print(f"   ❌ Download failed")
        stats["failed"] += 1

    time.sleep(0.5)

INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
index_partial = INDEX_FILE.with_name(INDEX_FILE.name + ".tmp")
with open(index_partial, "w", encoding="utf-8", newline="\n") as f:
    json.dump(index, f, indent=2, ensure_ascii=False)
    f.write("\n")
if index_partial.stat().st_size == 0:
    raise IOError(f"Clip index write failed: {INDEX_FILE}")
index_partial.replace(INDEX_FILE)

print()
print("=" * 74)
print("🎉 DOWNLOAD COMPLETE")
print("=" * 74)
print()
print(f"✅ Downloaded: {stats['downloaded']}")
print(f"⏭️  Existing:   {stats['existing']}")
print(f"❌ Failed:     {stats['failed']}")
print()
print(f"📚 Vault total: {len(index['clips'])} clips")
print()
print("🚀 Next: Run 06_build_mapping.py")
print()
