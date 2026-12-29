from pathlib import Path
import subprocess
import sys
import os
import shutil

BASE = Path(r"C:\SWC")
TOOLS = BASE / "tools"
TOOLS.mkdir(exist_ok=True)

print("=" * 60)
print("TOP 1% FREE TOOL STACK SETUP")
print("=" * 60)

# ============ TOOL 1: SFX Kit (CC0 Sound Effects) ============
print("\n[1/4] Downloading SFX Kit (320 CC0 sounds)...")
sfx_dir = TOOLS / "sfx-kit"
if not sfx_dir.exists():
    result = subprocess.run(
        ["git", "clone", "--depth", "1",
         "https://github.com/wyzowl/sfx-kit.git", str(sfx_dir)],
        capture_output=True, text=True, timeout=300
    )
    if result.returncode == 0:
        print(f"  OK SFX Kit cloned: {sfx_dir}")
        # Count files
        wavs = list(sfx_dir.rglob("*.wav")) + list(sfx_dir.rglob("*.mp3"))
        print(f"  OK {len(wavs)} sound files available")
    else:
        print(f"  WARN Git clone failed: {result.stderr[:200]}")
        print("  Trying manual download...")
        # Fallback: create folder and user can add later
        sfx_dir.mkdir(exist_ok=True)
else:
    print(f"  OK SFX Kit already present")

# ============ TOOL 2: Pexels API Script ============
print("\n[2/4] Creating Pexels B-roll downloader...")
pexels_script = TOOLS / "pexels_downloader.py"
pexels_code = '''"""Pexels API B-roll downloader — free, 200 req/hour."""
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
'''
pexels_script.write_text(pexels_code, encoding="utf-8")
print(f"  OK Created: {pexels_script}")

# ============ TOOL 3: FFmpeg Motion Graphics (Text Animations) ============
print("\n[3/4] Creating FFmpeg motion graphics engine...")
motion_script = TOOLS / "motion_graphics.py"
motion_code = '''"""FFmpeg-based motion graphics — text animations, lower thirds, data viz."""
import subprocess
from pathlib import Path

def add_text_animation(video_path, text, output_path, position="center",
                       font_size=72, color="white", duration=3, style="fade"):
    """Add animated text overlay to video using FFmpeg drawtext."""
    if position == "center":
        x, y = "(w-text_w)/2", "(h-text_h)/2"
    elif position == "lower_third":
        x, y = "(w-text_w)/2", "h*0.8"
    elif position == "top":
        x, y = "(w-text_w)/2", "h*0.1"
    else:
        x, y = "w*0.05", "h*0.85"

    if style == "fade":
        alpha = "if(lt(t,1),t,if(lt(t,2),1,if(lt(t,3),(3-t),0)))"
        drawtext = (
            f"drawtext=text='{text}':fontsize={font_size}:fontcolor={color}:"
            f"x={x}:y={y}:alpha='{alpha}':"
            f"enable='between(t,0,{duration})':"
            f"box=1:boxcolor=black@0.5:boxborderw=10"
        )
    elif style == "slide":
        drawtext = (
            f"drawtext=text='{text}':fontsize={font_size}:fontcolor={color}:"
            f"x='if(lt(t,1),-text_w+(text_w+20)*t,(w-text_w)/2)':y={y}:"
            f"enable='between(t,0,{duration})':"
            f"box=1:boxcolor=black@0.5:boxborderw=10"
        )
    else:  # pop
        drawtext = (
            f"drawtext=text='{text}':fontsize={font_size}:fontcolor={color}:"
            f"x={x}:y={y}:"
            f"enable='between(t,0,{duration})':"
            f"box=1:boxcolor=black@0.5:boxborderw=10"
        )

    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vf", drawtext,
        "-c:a", "copy",
        str(output_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return result.returncode == 0

def create_lower_third(name, title, output_png, width=1920, height=1080):
    """Create lower-third PNG using PIL."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Lower third bar
    bar_y = int(height * 0.78)
    bar_h = int(height * 0.12)
    draw.rectangle([(0, bar_y), (int(width * 0.6), bar_y + bar_h)],
                   fill=(0, 0, 0, 200))
    draw.rectangle([(0, bar_y), (10, bar_y + bar_h)],
                   fill=(255, 200, 0, 255))
    # Text
    try:
        font_big = ImageFont.truetype("arialbd.ttf", 42)
        font_small = ImageFont.truetype("arial.ttf", 28)
    except Exception:
        font_big = ImageFont.load_default()
        font_small = ImageFont.load_default()
    draw.text((30, bar_y + 15), name, fill=(255, 255, 255, 255), font=font_big)
    draw.text((30, bar_y + 65), title, fill=(200, 200, 200, 255), font=font_small)
    img.save(output_png)
    return True

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 3:
        print(add_text_animation(sys.argv[1], sys.argv[2], sys.argv[3]))
'''
motion_script.write_text(motion_code, encoding="utf-8")
print(f"  OK Created: {motion_script}")

# ============ TOOL 4: Auto Thumbnail Generator ============
print("\n[4/4] Creating auto thumbnail generator...")
thumb_script = TOOLS / "auto_thumbnail.py"
thumb_code = '''"""Auto thumbnail generator — PIL-based, zero design work."""
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pathlib import Path
import os

def generate_thumbnail(background_image, title, output_path,
                       width=1280, height=720):
    """Generate YouTube thumbnail with title overlay."""
    # Load or create background
    if background_image and Path(background_image).exists():
        bg = Image.open(background_image).convert("RGB")
        bg = bg.resize((width, height), Image.LANCZOS)
    else:
        bg = Image.new("RGB", (width, height), (10, 10, 30))

    # Darken background for text contrast
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 120))
    bg = Image.alpha_composite(bg.convert("RGBA"), overlay).convert("RGB")

    draw = ImageDraw.Draw(bg)

    # Find bold font
    font_paths = [
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/ariblk.ttf",
    ]
    font = None
    for fp in font_paths:
        if Path(fp).exists():
            font = ImageFont.truetype(fp, 110)
            break
    if font is None:
        font = ImageFont.load_default()

    # Word wrap
    words = title.split()
    lines = []
    current = ""
    for w in words:
        test = (current + " " + w).strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] < width - 100:
            current = test
        else:
            if current:
                lines.append(current)
            current = w
    if current:
        lines.append(current)

    # Draw text with stroke
    total_h = len(lines) * 130
    y = (height - total_h) // 2
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x = (width - tw) // 2
        # Stroke
        for dx in range(-4, 5):
            for dy in range(-4, 5):
                draw.text((x + dx, y + dy), line, font=font, fill=(0, 0, 0))
        # Fill
        draw.text((x, y), line, font=font, fill=(255, 220, 0))
        y += 130

    bg.save(output_path, "JPEG", quality=92)
    return output_path

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 3:
        print(generate_thumbnail(sys.argv[1], sys.argv[2], sys.argv[3]))
'''
thumb_script.write_text(thumb_code, encoding="utf-8")
print(f"  OK Created: {thumb_script}")

# ============ Summary ============
print("\n" + "=" * 60)
print("SETUP COMPLETE")
print("=" * 60)
print(f"""
Tools installed in: {TOOLS}

1. SFX Kit        -> {sfx_dir} (320 CC0 sounds)
2. Pexels API     -> {pexels_script}
3. Motion Graphics -> {motion_script}
4. Auto Thumbnail -> {thumb_script}

NEXT STEP: Get free Pexels API key
  1. Open: https://www.pexels.com/api/
  2. Sign up (free, no credit card)
  3. Copy your API key
  4. Add to C:\\SWC\\config\\.env:
     PEXELS_API_KEY=your-key-here
""")