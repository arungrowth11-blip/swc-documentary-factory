"""Pexels API B-roll downloader — free, 200 req/hour."""
import os
import requests
from pathlib import Path

PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "")
PEXELS_API = "https://api.pexels.com/videos/search"

def search_videos(query, per_page=5, orientation="landscape"):
    if not PEXELS_API_KEY:
        return []
    headers = {"Authorization": PEXELS_API_KEY}
    params = {"query": query, "per_page": per_page, "orientation": orientation}
    try:
        r = requests.get(PEXELS_API, headers=headers, params=params, timeout=15)
        r.raise_for_status()
        return r.json().get("videos", [])
    except Exception:
        return []

def download_best(query, output_dir, min_duration=3):
    videos = search_videos(query)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    downloaded = []
    for v in videos:
        duration = v.get("duration", 0)
        if duration < min_duration:
            continue
        files = v.get("video_files", [])
        hd = [f for f in files if f.get("height", 0) >= 720]
        if not hd:
            continue
        best = max(hd, key=lambda x: x.get("height", 0))
        url = best.get("link")
        if not url:
            continue
        vid_id = v.get("id")
        out_path = output_dir / f"pexels_{vid_id}.mp4"
        if out_path.exists():
            downloaded.append(str(out_path))
            continue
        try:
            r = requests.get(url, stream=True, timeout=60)
            r.raise_for_status()
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
            downloaded.append(str(out_path))
            if len(downloaded) >= 3:
                break
        except Exception:
            continue
    return downloaded

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2:
        q = sys.argv[1]
        out = sys.argv[2]
        print(download_best(q, out))
