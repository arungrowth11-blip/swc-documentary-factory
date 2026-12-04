"""
================================================================
ASSEMBLY - Buy Borrow Die Edition
================================================================
Uses 07b pattern but targets DYNAMIC_TOPIC_FOLDER package specifically.
- Reads clips_mapping.json (68 shots)
- Stretches clips to match voice duration
- Concatenates all clips
- Adds voice_en.mp3 as audio
- Outputs video_with_voice.mp4 (stereo)
================================================================
"""
import os
import json
import subprocess
import shutil
from pathlib import Path

# ============================================================
WORKING = Path(os.environ.get("SWC_WORKING_DIR", "C:/SWC/working"))
VAULT_DIR = Path(os.environ.get("SWC_VAULT_DIR", "C:/SWC/vault"))

TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
if not candidates:
    print("❌ DYNAMIC_TOPIC_FOLDER package not found")
    exit(1)

package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("🎬 ASSEMBLY - Buy Borrow Die")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

with open(output_dir / "clips_mapping.json", "r", encoding="utf-8") as f:
    mapping = json.load(f)

shotlist = package.get("shotlist", [])
voice_en = output_dir / "voice_en.mp3"

if not voice_en.exists():
    print("❌ voice_en.mp3 not found")
    exit(1)

# Get voice duration
def get_duration(path):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False
    )
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {probe.stderr[-300:]}")
    return float(probe.stdout.strip())

voice_dur = get_duration(voice_en)

print(f"🎙️ Voice duration: {voice_dur:.1f}s ({voice_dur/60:.2f} min)")
print(f"🎬 Total shots: {len(shotlist)}")
print(f"🗺️  Mapped clips: {len(mapping)}")
print()

# ============================================================
# TOTAL SHOT DURATION
# ============================================================
total_shot_dur = sum(s.get("duration", 6) for s in shotlist)
stretch = voice_dur / total_shot_dur

print(f"📏 Original shot duration: {total_shot_dur:.1f}s")
print(f"📏 Stretch factor: {stretch:.4f}x")
print()

# ============================================================
# BUILD ORDERED LIST
# ============================================================
ordered_shots = []
for shot in shotlist:
    sid = shot.get("shot_id", "")
    if sid in mapping:
        try:
            order = int(sid.split("_")[0])
        except (ValueError, IndexError) as exc:
            print(f"⚠️ Invalid shot order for {sid!r}: {exc}")
            order = 999
        ordered_shots.append({
            "shot_id": sid,
            "clip_path": mapping[sid],
            "original_duration": shot.get("duration", 6),
            "new_duration": shot.get("duration", 6) * stretch,
            "order": order
        })

ordered_shots.sort(key=lambda x: x["order"])

print(f"✅ Ordered {len(ordered_shots)} clips")
print()

# Show first 5
print("   First 5 (stretched):")
for s in ordered_shots[:5]:
    print(f"   {s['shot_id']}: {s['original_duration']}s → {s['new_duration']:.1f}s")
print()

# ============================================================
# TEMP FOLDER
# ============================================================
temp_dir = output_dir / "temp_assembly"
if temp_dir.exists():
    shutil.rmtree(temp_dir)
temp_dir.mkdir(parents=True, exist_ok=True)

# ============================================================
# NORMALIZE + STRETCH
# ============================================================
print("=" * 74)
print("🔧 NORMALIZING + STRETCHING CLIPS")
print("=" * 74)
print()

normalized_files = []
for i, shot in enumerate(ordered_shots, 1):
    clip_path = Path(shot["clip_path"])
    if not clip_path.is_absolute():
        clip_path = VAULT_DIR / clip_path
    if not clip_path.exists():
        # Try alternative paths
        clip_path = VAULT_DIR / "pixabay" / shot["clip_path"]
        if not clip_path.exists():
            clip_path = output_dir / "graphics_output" / Path(shot["clip_path"]).name
    if not clip_path.exists():
        raise FileNotFoundError(
            f"[{i}] {shot['shot_id']} mapped clip does not exist: {clip_path}"
        )

    out_name = f"{i:03d}_{shot['shot_id']}.mp4"
    out_path = temp_dir / out_name
    new_dur = shot["new_duration"]

    print(f"[{i}/{len(ordered_shots)}] {shot['shot_id']} → {new_dur:.1f}s")

    cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(clip_path),
        "-t", f"{new_dur:.3f}",
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-an",
        str(out_path)
    ]

    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=300, check=False
        )
        if r.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
            size_mb = out_path.stat().st_size / (1024 * 1024)
            print(f"   ✅ {size_mb:.1f} MB")
            normalized_files.append(out_path)
        else:
            print(f"   ❌ FFmpeg failed (exit {r.returncode}): {r.stderr[-300:]}")
    except Exception as e:
        print(f"   ❌ {str(e)[:80]}")

print()
print(f"✅ Normalized: {len(normalized_files)} clips")
print()
if len(normalized_files) != len(ordered_shots):
    raise RuntimeError(
        f"Only {len(normalized_files)}/{len(ordered_shots)} clips normalized; "
        "refusing to assemble an incomplete video"
    )

# ============================================================
# CONCATENATE
# ============================================================
print("=" * 74)
print("🔗 CONCATENATING")
print("=" * 74)
print()

concat_file = temp_dir / "concat.txt"
with open(concat_file, "w", encoding="utf-8") as f:
    for nf in normalized_files:
        path_str = str(nf).replace("\\", "/")
        f.write(f"file '{path_str}'\n")

temp_video = temp_dir / "temp_video.mp4"

print("⏳ Concat (15-25 min)...")
print()

cmd = [
    "ffmpeg", "-y",
    "-f", "concat", "-safe", "0",
    "-i", str(concat_file),
    "-c", "copy",
    str(temp_video)
]

try:
    r = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=2400, check=False
    )
    if r.returncode == 0 and temp_video.is_file() and temp_video.stat().st_size > 0:
        size_mb = temp_video.stat().st_size / (1024 * 1024)
        print(f"✅ Concat: {size_mb:.1f} MB")
    else:
        print(f"❌ Error: {r.stderr[-300:]}")
        exit(1)
except Exception as e:
    print(f"❌ {e}")
    exit(1)

# ============================================================
# ADD VOICE (STEREO)
# ============================================================
print()
print("=" * 74)
print("🎙️  ADDING VOICE (Stereo)")
print("=" * 74)
print()

final_video = output_dir / "video_with_voice.mp4"
partial_video = output_dir / "video_with_voice.partial.mp4"

cmd = [
    "ffmpeg", "-y",
    "-i", str(temp_video),
    "-i", str(voice_en),
    "-c:v", "copy",
    "-c:a", "aac",
    "-b:a", "192k",
    "-ac", "2",              # Stereo
    "-ar", "48000",          # 48kHz
    "-map", "0:v:0",
    "-map", "1:a:0",
    "-shortest",
    "-movflags", "+faststart",
    str(partial_video)
]

r = subprocess.run(
    cmd, capture_output=True, text=True, encoding="utf-8",
    errors="replace", timeout=1800, check=False
)

if r.returncode == 0 and partial_video.is_file() and partial_video.stat().st_size > 0:
    partial_video.replace(final_video)
    size_mb = final_video.stat().st_size / (1024 * 1024)
    dur = get_duration(final_video)
    if dur <= 0:
        raise RuntimeError(f"Assembled video has invalid duration: {dur}")
    print(f"✅ SUCCESS!")
    print(f"   File: {final_video.name}")
    print(f"   Size: {size_mb:.1f} MB")
    print(f"   Duration: {dur/60:.2f} min")
else:
    if partial_video.exists() and partial_video.stat().st_size == 0:
        partial_video.unlink()
    raise RuntimeError(
        f"FFmpeg failed with code {r.returncode}: {r.stderr[-500:]}"
    )

# ============================================================
# CLEANUP
# ============================================================
print()
print("🧹 Cleaning temp...")
try:
    shutil.rmtree(temp_dir)
    print("✅ Done")
except OSError as exc:
    print(f"⚠️  Temporary files retained for recovery: {exc}")

print()
print("=" * 74)
print("🎉 ASSEMBLY COMPLETE")
print("=" * 74)
print()
print(f"📁 Output: {final_video}")
print()
print("🎧 Preview:")
print(f"   start {final_video}")
print()
print("🚀 Next: Run 12_generate_subtitles.py + 20_srt_from_script.py")
print()