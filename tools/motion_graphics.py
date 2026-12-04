"""FFmpeg-based motion graphics — text animations, lower thirds, data viz."""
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
