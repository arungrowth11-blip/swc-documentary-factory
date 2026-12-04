"""
Shorts v2 - Fixed targeting + faster render.
Cuts 3 dramatic moments from final video, converts to vertical.
Sidecar SRT for each short.
"""
import os, json, subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
SHORT_COUNT = int(os.environ.get("SWC_SHORTS_COUNT", "3"))
TARGET_DURATION = int(os.environ.get("SWC_SHORTS_DURATION", "55"))

cands = sorted(
    (p for p in WORKING.glob(f"*{TOPIC_SLUG}/documentary_package.json")
     if p.parent.name == TOPIC_SLUG or p.parent.name.endswith(f"_{TOPIC_SLUG}")),
    key=lambda p: p.parent.name,
)
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    cands = [Path(package_override) / "documentary_package.json"]
if not cands:
    print(f"XX Package not found: {TOPIC_SLUG}")
    exit(1)
cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
pkg_file = cands[0]
output_dir = pkg_file.parent

VIDEO = output_dir / "SWC_FINAL_video.mp4"
SRT_EN = output_dir / "subtitles_en.srt"
SHORTS_DIR = output_dir / "shorts"

SHORTS_DIR.mkdir(exist_ok=True)

print(f"Package: {output_dir.name}")
print(f"Video: {VIDEO.name}")

if not VIDEO.exists():
    print(f"XX Video not found")
    exit(1)


def dur(p):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {p}: {r.stderr[-300:]}")
    return float(r.stdout.strip())


TOTAL = dur(VIDEO)
print(f"Duration: {TOTAL/60:.2f} min")

with open(pkg_file, encoding="utf-8") as f:
    pkg = json.load(f)
shots = pkg.get("shotlist", [])


def skey(s):
    try: return int(str(s.get("shot_id", "0")).split("_")[0])
    except (TypeError, ValueError, IndexError) as exc:
        print(f"WARN: invalid shot order ({exc}); sorting last")
        return 999


ordered = sorted(shots, key=skey)
total_shot = sum(s.get("duration", 6) for s in ordered)
stretch = TOTAL / total_shot if total_shot else 1.0

# Find key moments
hook_end = 0
climax_start = 0
act3_start = 0
cum = 0
for shot in ordered:
    sec = shot.get("section", "")
    if sec == "hook":
        hook_end = cum * stretch
    if sec == "act3" and act3_start == 0:
        act3_start = cum * stretch
    if sec == "climax" and climax_start == 0:
        climax_start = cum * stretch
    cum += shot.get("duration", 6)

print(f"Hook end: {hook_end:.1f}s")
print(f"Act3 start: {act3_start:.1f}s")
print(f"Climax: {climax_start:.1f}s")

# 3 shorts: hook, act3 mid, climax
SHORTS = [
    {"id": "short1", "start": 0, "dur": 55,
     "title": "Billionaires' Death Tax Trick"},
    {"id": "short2", "start": max(0, act3_start - 20), "dur": 55,
     "title": "The Step-Up Basis Loophole"},
    {"id": "short3", "start": max(0, climax_start - 15), "dur": 55,
     "title": "How the Rich Die Tax-Free"},
]
SHORTS = SHORTS[:SHORT_COUNT]
if SHORT_COUNT > len(SHORTS):
    anchors = [hook_end, act3_start, climax_start]
    while len(SHORTS) < SHORT_COUNT:
        anchor = anchors[(len(SHORTS) - 3) % len(anchors)]
        SHORTS.append({
            "id": f"short{len(SHORTS) + 1}",
            "start": max(0, anchor - TARGET_DURATION / 3),
            "dur": TARGET_DURATION,
            "title": f"{pkg.get('topic', 'Documentary')} highlight",
        })
for short in SHORTS:
    short["dur"] = min(TARGET_DURATION, max(0, TOTAL - short["start"]))
    if short["dur"] <= 0:
        raise ValueError(
            f"{short['id']} starts at {short['start']:.1f}s, beyond video duration {TOTAL:.1f}s"
        )

print()
print("Generating 3 shorts...")

for i, s in enumerate(SHORTS, 1):
    out = SHORTS_DIR / f"{s['id']}.mp4"
    partial = SHORTS_DIR / f"{s['id']}.partial.mp4"
    print(f"[{i}/{len(SHORTS)}] {s['id']} @ {s['start']:.0f}s ({s['dur']}s)")

    # Blurred bg + centered fg for vertical
    filter_complex = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=20:2[bgblur];"
        "[fg]scale=1080:-2[fgscale];"
        "[bgblur][fgscale]overlay=(W-w)/2:(H-h)/2,"
        "setsar=1,format=yuv420p[v]"
    )

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", str(int(s["start"])),
        "-i", str(VIDEO),
        "-t", f"{s['dur']:.3f}",
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "0:a",
        "-c:v", "libx264", "-preset", "fast", "-crf", "22",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        str(partial)
    ]

    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=600, check=False
        )
        if r.returncode == 0 and partial.is_file() and partial.stat().st_size > 0:
            partial.replace(out)
            size = out.stat().st_size / (1024 * 1024)
            print(f"     OK {out.name} ({size:.1f} MB)")
        else:
            raise RuntimeError(f"FFmpeg exited {r.returncode}: {r.stderr[-300:]}")
    except Exception as e:
        print(f"     XX {s['id']} failed: {type(e).__name__}: {str(e)[:300]}")
        raise

# Slice SRT for each short
if SRT_EN.exists():
    print()
    print("Generating sidecar SRTs...")
    with open(SRT_EN, encoding="utf-8") as f:
        srt_content = f.read()

    def parse_srt(c):
        blocks = []
        for block in c.strip().split("\n\n"):
            lines = block.split("\n")
            if len(lines) >= 3:
                try:
                    ts = lines[1]
                    start_s, end_s = ts.split(" --> ")
                    def to_sec(t):
                        t = t.replace(",", ".")
                        h, m, s = t.split(":")
                        return int(h) * 3600 + int(m) * 60 + float(s)
                    blocks.append({
                        "start": to_sec(start_s),
                        "end": to_sec(end_s),
                        "text": " ".join(lines[2:])
                    })
                except (ValueError, IndexError) as exc:
                    print(f"     WARN: skipping malformed SRT cue: {exc}")
        return blocks

    blocks = parse_srt(srt_content)

    def fmt(t):
        h = int(t // 3600)
        m = int((t % 3600) // 60)
        s = int(t % 60)
        ms = int((t - int(t)) * 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    for s in SHORTS:
        srt_out = SHORTS_DIR / f"{s['id']}.srt"
        short_end = s["start"] + s["dur"]
        filtered = []
        for b in blocks:
            if b["end"] > s["start"] and b["start"] < short_end:
                ns = max(0, b["start"] - s["start"])
                ne = min(s["dur"], b["end"] - s["start"])
                filtered.append({"start": ns, "end": ne, "text": b["text"]})

        srt_lines = []
        for j, b in enumerate(filtered, 1):
            srt_lines.append(str(j))
            srt_lines.append(f"{fmt(b['start'])} --> {fmt(b['end'])}")
            srt_lines.append(b["text"])
            srt_lines.append("")

        with open(srt_out, "w", encoding="utf-8") as f:
            f.write("\n".join(srt_lines))
        print(f"     OK {srt_out.name} ({len(filtered)} blocks)")

print()
print("=" * 60)
print("SHORTS COMPLETE")
print("=" * 60)
for f in sorted(SHORTS_DIR.glob("*")):
    if f.is_file():
        print(f"  {f.name}: {f.stat().st_size / 1024:.1f} KB")
