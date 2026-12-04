"""Auto thumbnail generator — PIL-based, zero design work."""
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
