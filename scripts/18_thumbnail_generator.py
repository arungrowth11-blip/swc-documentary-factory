"""Generate 3 thumbnail variants. Robust package discovery."""
from pathlib import Path
import json, sys, os

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "factory"))
from font_utils import find_font_path


def find_package():
    # 1) Env var
    env_dir = os.environ.get("SWC_PACKAGE_DIR")
    if env_dir:
        p = Path(env_dir) / "documentary_package.json"
        if p.exists():
            return p
    # 2) Walk up from CWD
    cur = Path.cwd()
    for _ in range(5):
        candidate = cur / "documentary_package.json"
        if candidate.exists():
            return candidate
        if cur.parent == cur:
            break
        cur = cur.parent
    # 3) Search recent packages in the configured working directory.
    working = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
    if working.exists():
        try:
            topic_slug = os.environ.get("SWC_TOPIC_SLUG", "").strip()
            packages = [
                candidate
                for candidate in working.glob("*/documentary_package.json")
                if not topic_slug
                or candidate.parent.name == topic_slug
                or candidate.parent.name.endswith(f"_{topic_slug}")
            ]
            packages.sort(
                key=lambda candidate: candidate.stat().st_mtime,
                reverse=True,
            )
            if packages:
                return packages[0]
        except OSError as e:
            print(f"[THUMB-WARN] working dir scan failed: {e}", file=sys.stderr)
    return None


def main():
    pkg = find_package()
    if not pkg:
        print("[THUMB-FAIL] documentary_package.json not found. "
              "Set SWC_PACKAGE_DIR or run from package folder.", file=sys.stderr)
        sys.exit(1)
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as e:
        print(f"[THUMB-FAIL] PIL missing: {e}", file=sys.stderr)
        sys.exit(1)
    with open(pkg, "r", encoding="utf-8") as f:
        data = json.load(f)
    titles = data.get("titles") or ["Documentary"]
    title = str(titles[0]) if titles else "Documentary"
    font = None
    font_path = find_font_path("sans", bold=True)
    if font_path:
        try:
            font = ImageFont.truetype(str(font_path), 85)
        except OSError as e:
            print(f"[THUMB-WARN] Font load failed {font_path}: {e}", file=sys.stderr)
    if font is None:
        font = ImageFont.load_default()
        print("[THUMB-WARN] Using default font", file=sys.stderr)

    work_dir = pkg.parent
    variants = [
        ("thumbnail_v1.jpg", title[:50], (220, 30, 30)),
        ("thumbnail_v2_person.jpg", title[:30] + " EXPOSED", (30, 60, 200)),
        ("thumbnail_v3_symbol.jpg", title[:30] + " SECRET", (200, 140, 20)),
    ]
    created = 0
    for fname, text, color in variants:
        out = work_dir / fname
        if out.exists():
            print(f"[THUMB-SKIP] {fname} exists")
            created += 1
            continue
        img = Image.new("RGB", (1280, 720), (12, 12, 22))
        draw = ImageDraw.Draw(img)
        words = text.split()
        lines = [" ".join(words[:4]), " ".join(words[4:8])]
        lines = [l for l in lines if l]
        y = 250
        for line in lines[:2]:
            try:
                bb = draw.textbbox((0, 0), line, font=font)
                tw = bb[2] - bb[0]
            except (AttributeError, ValueError, TypeError) as e:
                tw = len(line) * 40
                print(f"[THUMB-WARN] textbbox fallback: {e}", file=sys.stderr)
            x = (1280 - tw) // 2
            for dx, dy in [(-2, -2), (2, 2), (-2, 2), (2, -2)]:
                draw.text((x + dx, y + dy), line, font=font, fill=(0, 0, 0))
            draw.text((x, y), line, font=font, fill=color)
            y += 130
        img.save(out, "JPEG", quality=92)
        print(f"[THUMB-OK] {fname}")
        created += 1
    if created == 0:
        print("[THUMB-FAIL] No thumbnails created", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
