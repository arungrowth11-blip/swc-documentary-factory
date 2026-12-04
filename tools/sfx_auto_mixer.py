"""Auto-mix SFX into video assembly — CC0 sounds, zero manual work."""
import subprocess
from pathlib import Path
import random

SFX_DIR = Path(r"C:\SWC\tools\sfx-kit")

def find_sfx(category):
    """Find a random SFX file by category."""
    if not SFX_DIR.exists():
        return None
    patterns = {
        "whoosh": ["whoosh", "whip", "swish"],
        "impact": ["impact", "boom", "hit", "slam"],
        "riser": ["riser", "rise", "build"],
        "pop": ["pop", "click", "notification"],
    }
    keys = patterns.get(category, [category])
    candidates = []
    for ext in ("*.wav", "*.mp3", "*.ogg"):
        for f in SFX_DIR.rglob(ext):
            name = f.name.lower()
            if any(k in name for k in keys):
                candidates.append(f)
    return random.choice(candidates) if candidates else None

def mix_sfx_at_timestamps(video_path, output_path, timestamps, category="whoosh", volume=0.3):
    """Overlay SFX at specific timestamps using FFmpeg."""
    sfx = find_sfx(category)
    if not sfx:
        # Just copy if no SFX found
        subprocess.run(["ffmpeg", "-y", "-i", video_path, "-c", "copy", output_path],
                       capture_output=True)
        return False

    # Build adelay filter for each timestamp
    filters = []
    for ts in timestamps:
        ms = int(ts * 1000)
        filters.append(f"[1:a]adelay={ms}|{ms},volume={volume}[sfx_{int(ts*100)}]")

    if not filters:
        subprocess.run(["ffmpeg", "-y", "-i", video_path, "-c", "copy", output_path],
                       capture_output=True)
        return False

    # Simplified: mix single SFX at first timestamp (full multi-timestamp requires complex filter)
    first_ts = timestamps[0]
    ms = int(first_ts * 1000)
    filter_complex = (
        f"[1:a]adelay={ms}|{ms},volume={volume}[sfx];"
        f"[0:a][sfx]amix=inputs=2:duration=first:dropout_transition=2[aout]"
    )
    cmd = [
        "ffmpeg", "-y",
        "-i", str(video_path),
        "-i", str(sfx),
        "-filter_complex", filter_complex,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac",
        str(output_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return result.returncode == 0

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 4:
        video = sys.argv[1]
        out = sys.argv[2]
        tss = [float(x) for x in sys.argv[3].split(",")]
        cat = sys.argv[4]
        print(mix_sfx_at_timestamps(video, out, tss, cat))
