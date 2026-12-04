"""Extract a frame and apply the thumbnail text configured for this topic."""

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "factory"))
from font_utils import find_font_path

WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
CONFIG_PATH = Path(
    os.environ.get("SWC_CONFIG_PATH", str(REPO_ROOT / "factory" / "config_video2.yaml"))
)
THUMBNAIL_GOLD = (255, 215, 0)


def run_checked(command):
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Command exited {result.returncode}: {result.stderr[-500:]}")
    return result.stdout.strip()


def media_duration(path):
    raw = run_checked(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ]
    )
    duration = float(raw)
    if duration <= 0:
        raise ValueError(f"Invalid video duration: {duration}")
    return duration


def load_font(size, bold=True):
    path = find_font_path("serif", bold=bold)
    if path:
        try:
            return ImageFont.truetype(str(path), size)
        except OSError as exc:
            print(f"WARN: could not load {path}: {exc}")
    print("WARN: using Pillow's default font")
    return ImageFont.load_default()


def draw_outlined_text(draw, position, text, font, fill, radius=3):
    x, y = position
    for dx in range(-radius, radius + 1):
        for dy in range(-radius, radius + 1):
            if abs(dx) == radius or abs(dy) == radius:
                draw.text((x + dx, y + dy), text, font=font, fill=(0, 0, 0))
    draw.text(position, text, font=font, fill=fill)


def has_green_palette_element(image):
    """Return True when a visible area contains strongly green pixels."""
    rgb = image.convert("RGB")
    pixels = rgb.load()
    step = 2
    green_pixels = sum(
        1
        for y in range(0, rgb.height, step)
        for x in range(0, rgb.width, step)
        for red, green, blue in (pixels[x, y],)
        if green >= 70 and green - red >= 35 and green - blue >= 30
    )
    sampled_pixels = ((rgb.width + step - 1) // step) * ((rgb.height + step - 1) // step)
    return green_pixels >= max(4, int(sampled_pixels * 0.0002))


def apply_black_gold_palette(image):
    """Recreate a thumbnail from a black-to-gold duotone source image."""
    return ImageOps.colorize(
        image.convert("L"), black=(0, 0, 0), white=THUMBNAIL_GOLD,
        blackpoint=0, whitepoint=255,
    )


def render_thumbnail_variant(image, filename, overlay, subtext):
    """Render one configured text/layout variant on the supplied source frame."""
    variant = image.copy()
    draw = ImageDraw.Draw(variant)
    main_font = load_font(200)
    sub_font = load_font(56)
    position = (60, 300)
    if filename == "thumbnail_v2_person.jpg":
        center_x, center_y = 1030, 355
        draw.ellipse((center_x - 82, center_y - 130, center_x + 82, center_y + 34),
                     fill=THUMBNAIL_GOLD, outline=THUMBNAIL_GOLD, width=6)
        draw.ellipse((center_x - 190, center_y + 70, center_x + 190, center_y + 510),
                     fill=THUMBNAIL_GOLD, outline=THUMBNAIL_GOLD, width=6)
    elif filename == "thumbnail_v3_symbol.jpg":
        draw.rounded_rectangle((900, 155, 1200, 565), radius=24,
                               fill=(12, 12, 12), outline=THUMBNAIL_GOLD, width=12)
        draw.text((955, 275), "$", font=load_font(190), fill=THUMBNAIL_GOLD)
    draw.text((position[0] + 6, position[1] + 6), overlay,
              font=main_font, fill=(0, 0, 0))
    draw_outlined_text(draw, position, overlay, main_font, THUMBNAIL_GOLD, radius=5)
    if subtext and filename == "thumbnail_v1.jpg":
        draw_outlined_text(draw, (60, 550), subtext, sub_font, THUMBNAIL_GOLD, radius=3)
    return variant


def main():
    candidates = sorted(
        (
            path
            for path in WORKING.glob(f"*{TOPIC_SLUG}/documentary_package.json")
            if path.parent.name == TOPIC_SLUG or path.parent.name.endswith(f"_{TOPIC_SLUG}")
        ),
        key=lambda path: path.parent.name,
    )
    package_override = os.environ.get("SWC_PACKAGE_DIR")
    if package_override:
        candidates = [Path(package_override) / "documentary_package.json"]
    if not candidates:
        raise FileNotFoundError(f"No package found for topic slug {TOPIC_SLUG!r}")
    output_dir = candidates[-1].parent
    video = output_dir / "SWC_FINAL_video.mp4"
    if not video.is_file() or video.stat().st_size == 0:
        raise FileNotFoundError(f"Final video missing or empty: {video}")

    try:
        with CONFIG_PATH.open("r", encoding="utf-8-sig") as stream:
            config = yaml.safe_load(stream)
        with candidates[-1].open("r", encoding="utf-8-sig") as stream:
            package = json.load(stream)
    except (OSError, yaml.YAMLError, json.JSONDecodeError, UnicodeError) as exc:
        raise RuntimeError(f"Could not load config/package: {exc}") from exc

    variants = config["thumbnail"].get("variants", {})
    if not isinstance(variants, dict):
        raise ValueError("thumbnail.variants must be an object")
    overlays = {
        "thumbnail_v1.jpg": str(variants.get("v1", config["thumbnail"]["text_overlay"])).strip(),
        "thumbnail_v2_person.jpg": str(variants.get("v2_person", "WHO BENEFITS?")).strip(),
        "thumbnail_v3_symbol.jpg": str(variants.get("v3_symbol", "THE TAX RESET")).strip(),
    }
    subtext = str(config["thumbnail"].get("subtext", "")).strip()
    if any(not overlay for overlay in overlays.values()):
        raise ValueError("All thumbnail variant overlays must be non-empty")

    thumbnail_dir = output_dir / "thumbnails"
    thumbnail_dir.mkdir(exist_ok=True)
    duration = media_duration(video)
    timestamps = [timestamp for timestamp in (15, 45, 180, 380, 520) if timestamp < duration]
    if not timestamps:
        timestamps = [max(0, int(duration / 2))]

    best_frame = None
    best_brightness = -1
    for timestamp in timestamps:
        frame = thumbnail_dir / f"frame_{timestamp}s.jpg"
        run_checked(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-ss", str(timestamp), "-i", str(video),
                "-frames:v", "1", "-q:v", "2",
                "-vf", "scale=1920:1080", str(frame),
            ]
        )
        if not frame.is_file() or frame.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg succeeded without writing a frame: {frame}")
        with Image.open(frame) as source:
            image = source.convert("RGB")
        brightness = sum(ImageStat.Stat(image).mean) / 3
        print(f"Frame {timestamp}s brightness {brightness:.1f}")
        if brightness > best_brightness:
            best_brightness = brightness
            best_frame = frame

    if best_frame is None:
        raise RuntimeError("No usable frame was extracted")

    with Image.open(best_frame) as source:
        image = source.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    image = ImageEnhance.Brightness(image).enhance(0.85)
    image = ImageEnhance.Contrast(image).enhance(1.15)

    vignette = Image.new("L", (1280, 720), 0)
    vignette_draw = ImageDraw.Draw(vignette)
    center_x, center_y = 640, 360
    max_radius = int(math.sqrt(center_x ** 2 + center_y ** 2))
    for radius in range(max_radius, 0, -20):
        alpha = int(255 * (1 - (radius / max_radius) ** 2))
        vignette_draw.ellipse(
            [center_x - radius, center_y - radius, center_x + radius, center_y + radius],
            fill=alpha,
        )
    vignette = vignette.filter(ImageFilter.GaussianBlur(80))
    image = Image.composite(image, Image.new("RGB", (1280, 720), (0, 0, 0)), vignette)

    palette_image = None
    for filename, overlay in overlays.items():
        variant = render_thumbnail_variant(image, filename, overlay, subtext)
        if has_green_palette_element(variant):
            print(
                f"PALETTE VIOLATION: green detected in {filename}; "
                "regenerating it with the black/gold palette"
            )
            if palette_image is None:
                palette_image = apply_black_gold_palette(image)
            variant = render_thumbnail_variant(
                palette_image, filename, overlay, subtext
            )
            if has_green_palette_element(variant):
                raise RuntimeError(
                    f"Green palette violation remains after regeneration: {filename}"
                )
        final = thumbnail_dir / filename
        partial = final.with_name(final.stem + ".partial" + final.suffix)
        variant.save(partial, "JPEG", quality=92, optimize=True)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise RuntimeError(f"Thumbnail write failed: {partial}")
        partial.replace(final)
        print(f"Thumbnail saved: {final} ({final.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Thumbnail generation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
