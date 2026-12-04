"""
Verify LUTs (FFmpeg) and Fonts (PIL) actually work.
"""
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]

print("=" * 60)
print("ASSET VERIFICATION")
print("=" * 60)

luts_dir = REPO_ROOT / "assets" / "luts"
fonts_dir = REPO_ROOT / "assets" / "fonts"
sfx_dir = REPO_ROOT / "assets" / "sfx"

# --- LUT Test ---
print("\n1. LUT Test (warm_gold.cube)")
test_lut = luts_dir / "warm_gold.cube"
test_jpg = REPO_ROOT / "assets" / "test_lut.jpg"

if test_lut.exists():
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=gray:s=480x270:d=1",
        "-vf", f"lut3d='{test_lut}'",
        "-frames:v", "1", str(test_jpg)
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if r.returncode == 0 and test_jpg.exists():
        print(f"   OK: LUT applies correctly")
        test_jpg.unlink()
    else:
        print(f"   FAILED: {r.stderr[-200:]}")
else:
    print(f"   LUT not found")

# --- Font Test ---
print("\n2. Font Test")
for f in fonts_dir.glob("*.ttf"):
    try:
        font = ImageFont.truetype(str(f), 40)
        img = Image.new("RGB", (400, 100), (30, 30, 30))
        draw = ImageDraw.Draw(img)
        draw.text((20, 20), "TEST 123", font=font, fill=(212, 175, 55))
        print(f"   OK: {f.name}")
    except Exception as e:
        print(f"   FAILED: {f.name} - {str(e)[:80]}")

# --- SFX Test ---
print("\n3. SFX Test")
for f in sfx_dir.glob("*.mp3"):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(f)],
        capture_output=True, text=True, timeout=10
    )
    if r.returncode != 0:
        print(f"[verify_assets] ffprobe failed rc={r.returncode}: {r.stderr[:200]}")
        continue
    try:
        dur = float(r.stdout.strip())
        print(f"   OK: {f.name} ({dur:.2f}s)")
    except (TypeError, ValueError) as e:
        print(f"[verify_assets] parse error: {e}")
        print(f"   FAILED: {f.name}")

print()
print("=" * 60)
print("VERIFICATION COMPLETE")
print("=" * 60)
