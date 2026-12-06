
import os
import sys
import unicodedata
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
FACTORY_HELPERS = REPO_ROOT / "factory"
sys.path.insert(0, str(FACTORY_HELPERS))

load_dotenv(
    os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env")),
    override=False,
)


def _normalize_ascii_text(text):
    if not isinstance(text, str):
        text = str(text)
    replacements = str.maketrans({
        "\u00a0": " ",
        "\u2002": " ",
        "\u2003": " ",
        "\u2009": " ",
        "\u202f": " ",
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": " - ",
        "\u2013": " - ",
        "\u2014": " - ",
        "\u2015": " - ",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u02bc": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2022": "-",
        "\u2026": "...",
        "\u00c6": "AE",
        "\u00e6": "ae",
        "\u0152": "OE",
        "\u0153": "oe",
        "\u00df": "ss",
        "\u00d8": "O",
        "\u00f8": "o",
        "\u0141": "L",
        "\u0142": "l",
    })
    normalized = unicodedata.normalize("NFKD", text.translate(replacements))
    ascii_characters = []
    for character in normalized:
        if character.isascii():
            ascii_characters.append(
                character
                if character.isprintable() or character.isspace()
                else " "
            )
        elif character.isspace():
            ascii_characters.append(" ")
        elif not unicodedata.category(character).startswith("M"):
            ascii_characters.append(" ")
    return " ".join("".join(ascii_characters).split())


def _ascii_safe_log(value):
    return str(value).encode("ascii", "backslashreplace").decode("ascii")


def _cinematic_documentary_prompt(prompt):
    subject = _normalize_ascii_text(prompt)
    if not subject:
        return ""
    number_words = (
        r"zero|oh|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
        r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
        r"eighty|ninety|hundred|thousand|million|billion|trillion|point|and"
    )
    subject = re.sub(
        r"\b(?:(?:less|more)\s+than\s+|up\s+to\s+|about\s+|around\s+)?"
        rf"(?:{number_words})(?:[\s-]+(?:{number_words})){{0,8}}\s+"
        r"(?:percent|dollars?)\b",
        " ",
        subject,
        flags=re.IGNORECASE,
    )
    subject = re.sub(
        r"(?:US\$|USD|\$)\s*\d[\d,.]*"
        r"(?:\s*(?:thousand|million|billion|trillion|[KMBT]))?",
        " ",
        subject,
        flags=re.IGNORECASE,
    )
    subject = re.sub(
        r"\b\d[\d,.]*\s*(?:%|percent)?\b"
        r"|\b(?:18|19|20|21)\d{2}\b"
        r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",
        " ",
        subject,
        flags=re.IGNORECASE,
    )
    subject = re.sub(
        r"\b(?:(?:bar|line|pie|area)\s+)?charts?\b"
        r"|\b(?:flow|process)\s+diagrams?\b"
        r"|\bsource\s+cards?\b"
        r"|\b(?:tables?|forms?|graphs?|labels?|captions?|typography|"
        r"texts?|digits?|numbers?|words?|letters?|stamps?|seals?|"
        r"signage|logos?|watermarks?)\b",
        " ",
        subject,
        flags=re.IGNORECASE,
    )
    subject = _normalize_ascii_text(subject)
    if not subject:
        subject = "A realistic institutional financial planning scene"
    return (
        f"{subject}, premium investigative documentary still, "
        "cinematic photographic realism, moody chiaroscuro lighting, "
        "rich shadows, shallow depth of field, subtle film grain, "
        "authentic architectural, financial, or institutional atmosphere "
        "only when relevant to the subject, intentional 16:9 widescreen "
        "composition. STRICTLY TEXT-FREE AND MARK-FREE: NO TEXT, NO "
        "TYPOGRAPHY, NO WORDS, NO LETTERS, NO DIGITS, NO NUMBERS, NO FORMS, "
        "NO STAMPS, NO SEALS, NO TABLES, NO CHARTS, NO LABELS, NO SIGNAGE, "
        "NO LOGOS, NO WATERMARKS, NO CAPTIONS, NO HANDWRITING, NO PRINTED "
        "MARKINGS, NO PSEUDO-TEXT OR GIBBERISH CHARACTERS. Do not depict "
        "writing or markings, including content mentioned in the source "
        "description."
    )


# --- GOOGLE AI STUDIO IMAGE GENERATION ---
def generate_ai_shot(prompt, duration=5, shot_id=None):
    """Generate and save a 16:9 still image for a shot."""
    import base64
    import binascii
    import io
    import re

    import requests
    from pathlib import Path
    from PIL import Image

    load_dotenv(
        os.environ.get("SWC_ENV_FILE") or str(REPO_ROOT / "config" / ".env"),
        override=False,
    )
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("   [AI-ERR] No GEMINI_API_KEY found.")
        return None
    if not isinstance(prompt, str) or not prompt.strip():
        print("   [AI-ERR] Prompt must be a non-empty string.")
        return None
    if shot_id is None or not str(shot_id).strip():
        print("   [AI-ERR] A shot_id is required to name the generated image.")
        return None

    package_dir = globals().get("output_dir")
    if package_dir is None:
        print("   [AI-ERR] The current package directory is not initialized.")
        return None

    safe_shot_id = re.sub(
        r"[^A-Za-z0-9._-]+",
        "_",
        _normalize_ascii_text(str(shot_id)),
    ).strip("._-")
    if not safe_shot_id:
        print("   [AI-ERR] shot_id contains no usable filename characters.")
        return None

    image_model = os.environ.get(
        "GOOGLE_IMAGE_MODEL", "gemini-nano-banana-2.1"
    ).strip() or "gemini-nano-banana-2.1"
    request_body = {
        "model": image_model,
        "input": (
            f"{_cinematic_documentary_prompt(prompt)}\n\n"
            "Create one wide 16:9 landscape image suitable for a documentary video."
        ),
        "response_format": {
            "type": "image",
            "mime_type": "image/jpeg",
            "aspect_ratio": "16:9",
            "image_size": "2K",
        },
    }

    output_path = Path(package_dir) / f"ai_generated_{safe_shot_id}.jpg"
    temporary_path = output_path.with_name(
        f"{output_path.stem}.partial.jpg"
    )
    try:
        response = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
                "Api-Revision": "2026-05-20",
            },
            json=request_body,
            timeout=180,
        )
        response.raise_for_status()
        response_data = response.json()
        if not isinstance(response_data, dict):
            raise ValueError("Google image API returned an invalid response")
        api_error = response_data.get("error")
        if api_error:
            if isinstance(api_error, dict):
                api_error = api_error.get("message", api_error)
            raise ValueError(f"Google image API error: {api_error}")

        image_payload = response_data.get("output_image")
        image_data = (
            image_payload.get("data")
            if isinstance(image_payload, dict)
            else None
        )
        if not image_data and isinstance(response_data.get("output"), list):
            for output_item in response_data["output"]:
                if isinstance(output_item, dict) and output_item.get("type") == "image":
                    image_data = output_item.get("data")
                    if image_data:
                        break
        if not isinstance(image_data, str) or not image_data:
            raise ValueError("Google image API response contained no image data")
        if image_data.startswith("data:"):
            image_data = image_data.split(",", 1)[-1]

        image_bytes = base64.b64decode(image_data, validate=True)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(io.BytesIO(image_bytes)) as generated_image:
            generated_image.convert("RGB").save(
                temporary_path,
                format="JPEG",
                quality=95,
                optimize=True,
            )
        temporary_path.replace(output_path)
        print(_ascii_safe_log(
            f"   [Google AI] Saved generated image: {output_path}"
        ))
        return str(output_path)
    except (
        requests.RequestException,
        binascii.Error,
        OSError,
        TypeError,
        ValueError,
    ) as exc:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError as cleanup_error:
            print(_ascii_safe_log(
                f"   [AI-WARN] Could not remove partial image: {cleanup_error}"
            ))
        print(_ascii_safe_log(
            f"   [AI-ERR] Image generation failed ({type(exc).__name__}): {exc}"
        ))
        return None
# ---------------------------------------------------

def generate_cinematic_ai_video(prompt, shot_id, output_dir):
    """Generate a Cloudflare FLUX.1-schnell image and animate it with Ken Burns."""
    import base64
    import binascii
    import io
    import re
    import subprocess
    from pathlib import Path
    from urllib.parse import quote

    import requests
    from PIL import Image

    cf_account_id = os.environ.get("CF_ACCOUNT_ID", "").strip()
    cf_api_token = os.environ.get("CF_API_TOKEN", "").strip()
    if not cf_account_id or not cf_api_token:
        print("[CF-ERR] CF_ACCOUNT_ID or CF_API_TOKEN missing")
        return None
    if (
        not cf_account_id.isascii()
        or any(character.isspace() for character in cf_account_id)
        or not cf_api_token.isascii()
        or any(character.isspace() for character in cf_api_token)
    ):
        print(
            "[CF-ERR] Cloudflare credentials must be ASCII "
            "without embedded whitespace."
        )
        return None

    if not isinstance(prompt, str) or not prompt.strip():
        print("[CF-ERR] Prompt must be a non-empty string.")
        return None
    prompt = _normalize_ascii_text(prompt)
    if not prompt:
        print("[CF-ERR] Prompt contains no usable text after ASCII normalization.")
        return None
    if not prompt.isascii():
        print("[CF-ERR] Prompt could not be normalized to ASCII.")
        return None
    if shot_id is None or not str(shot_id).strip():
        print("[CF-ERR] A shot_id is required.")
        return None

    safe_shot_id = re.sub(
        r"[^A-Za-z0-9._-]+",
        "_",
        _normalize_ascii_text(str(shot_id)),
    ).strip("._-")
    if not safe_shot_id:
        print("[CF-ERR] shot_id contains no usable filename characters.")
        return None
    try:
        output_directory = Path(output_dir)
    except (TypeError, ValueError) as exc:
        print(f"[CF-ERR] Invalid output directory: {_ascii_safe_log(exc)}")
        return None

    image_path = output_directory / f"ai_generated_{safe_shot_id}.jpg"
    temporary_image_path = image_path.with_name(
        f"{image_path.stem}.partial.jpg"
    )
    video_path = output_directory / f"{safe_shot_id}.mp4"
    temporary_video_path = video_path.with_name(
        f"{video_path.stem}.partial.mp4"
    )
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        prompt = _cinematic_documentary_prompt(prompt)
        endpoint = (
            "https://api.cloudflare.com/client/v4/accounts/"
            f"{quote(cf_account_id, safe='')}/ai/run/"
            "@cf/black-forest-labs/flux-1-schnell"
        )
        response = requests.post(
            endpoint,
            headers={"Authorization": f"Bearer {cf_api_token}"},
            json={"prompt": prompt, "steps": 4},
            timeout=180,
        )
        response.raise_for_status()

        content_type = (
            response.headers.get("content-type", "")
            .split(";", 1)[0]
            .strip()
            .lower()
        )
        if content_type.startswith("image/"):
            image_bytes = response.content
        else:
            try:
                response_data = response.json()
            except ValueError as exc:
                raise ValueError(
                    "Cloudflare returned neither image bytes nor valid JSON "
                    f"(content type: {content_type or 'unknown'})."
                ) from exc
            if not isinstance(response_data, dict):
                raise ValueError("Cloudflare returned an invalid JSON response.")

            api_errors = response_data.get("errors")
            if api_errors:
                error_items = (
                    api_errors if isinstance(api_errors, list) else [api_errors]
                )
                error_messages = []
                for error_item in error_items:
                    if isinstance(error_item, dict):
                        error_item = (
                            error_item.get("message")
                            or error_item.get("code")
                            or "unspecified API error"
                        )
                    if error_item:
                        error_messages.append(_ascii_safe_log(error_item))
                raise RuntimeError(
                    "Cloudflare API error: "
                    + ("; ".join(error_messages) or "unspecified API error")
                )

            result_data = response_data.get("result")
            if not isinstance(result_data, dict):
                raise ValueError(
                    "Cloudflare JSON response did not contain an image result."
                )
            encoded_image = result_data.get("image")
            if not isinstance(encoded_image, str) or not encoded_image.strip():
                raise ValueError(
                    "Cloudflare JSON response did not contain base64 image data."
                )
            encoded_image = encoded_image.strip()
            if encoded_image.startswith("data:"):
                image_header, separator, encoded_image = encoded_image.partition(",")
                if not separator or ";base64" not in image_header.casefold():
                    raise ValueError("Cloudflare returned an invalid image data URI.")
            try:
                image_bytes = base64.b64decode(encoded_image, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(
                    "Cloudflare returned invalid base64 image data."
                ) from exc

        if not image_bytes:
            raise ValueError("Cloudflare returned an empty image.")
        with Image.open(io.BytesIO(image_bytes)) as generated_image:
            generated_image.verify()
        with Image.open(io.BytesIO(image_bytes)) as generated_image:
            generated_image.convert("RGB").save(
                temporary_image_path,
                format="JPEG",
                quality=95,
                optimize=True,
            )
        temporary_image_path.replace(image_path)

        zoompan_filter = (
            "zoompan=z='min(zoom+0.0015,1.5)':d=125:"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            "s=1920x1080,fps=25"
        )
        command = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-i", str(image_path),
            "-vf", zoompan_filter,
            "-c:v", "libx264", "-preset", "superfast", "-crf", "22",
            "-t", "7.5", "-pix_fmt", "yuv420p",
            str(temporary_video_path),
        ]
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"FFmpeg failed (exit {result.returncode}): {result.stderr[-500:]}"
            )
        if not temporary_video_path.is_file() or temporary_video_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced no non-empty MP4.")
        if not _validate_mp4(temporary_video_path):
            raise RuntimeError("FFmpeg produced an invalid MP4.")

        temporary_video_path.replace(video_path)
        print(
            "[CF] Generated cinematic video: "
            f"{_ascii_safe_log(video_path)}"
        )
        return str(video_path)
    except (
        requests.RequestException,
        binascii.Error,
        OSError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
        RuntimeError,
        Image.DecompressionBombError,
    ) as exc:
        for partial_path in (temporary_image_path, temporary_video_path):
            try:
                partial_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                print(
                    "[CF-WARN] Could not remove partial output "
                    f"{_ascii_safe_log(partial_path)}: "
                    f"{_ascii_safe_log(cleanup_error)}"
                )
        print(
            "[CF-ERR] Cloudflare cinematic generation failed "
            f"({_ascii_safe_log(type(exc).__name__)}): "
            f"{_ascii_safe_log(exc)}"
        )
        return None


"""
================================================================
UNIVERSAL GRAPHICS GENERATOR v2 (REAL CONTENT)
================================================================
Reads LLM-generated descriptions and renders DISTINCT visuals
for each shot — not dummy templates.

v2 UPGRADES:
  ✓ Parses graphic_description to extract REAL content
  ✓ Subtype detection for "concept" (spiral/hand/chart/leverage)
  ✓ Dynamic entities for flow_diagram
  ✓ Parsed title + amount for document
  ✓ Parsed percentages for comparison
  ✓ Radial glow + film grain + vignette (cinematic depth)
  ✓ Title banner + subtitle from description
  ✓ Distinct visual per shot — no two look identical
================================================================
"""
import io
import re
import json
import sys
import math
import subprocess
import random
import tempfile
import textwrap
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
from repair_engine import _number_to_words

# ============================================================
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working"))).expanduser()
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "").strip()
package_override = os.environ.get("SWC_PACKAGE_DIR", "").strip()
if package_override:
    override_path = Path(package_override).expanduser()
    candidates = [
        override_path / "documentary_package.json"
        if override_path.is_dir()
        else override_path
    ]
elif len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
    cli_path = Path(sys.argv[1]).expanduser()
    candidates = [
        cli_path / "documentary_package.json"
        if cli_path.is_dir()
        else cli_path
    ]
elif TOPIC_SLUG:
    candidates = list(
        WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json")
    )
else:
    candidates = list(WORKING.rglob("documentary_package.json"))
candidates = [
    candidate for candidate in candidates
    if candidate.is_file()
]
if not candidates:
    print(_ascii_safe_log(
        f"[08b-ERR] No documentary_package.json found in {WORKING}. "
        "Set SWC_PACKAGE_DIR or SWC_TOPIC_SLUG to select a package."
    ))
    sys.exit(1)

package_file = max(candidates, key=lambda candidate: candidate.stat().st_mtime)
output_dir = package_file.parent
VAULT_DIR = output_dir / "graphics_output"
VAULT_DIR.mkdir(exist_ok=True)

print("=" * 74)
print("UNIVERSAL GRAPHICS GENERATOR v2 (REAL CONTENT)")
print("=" * 74)
print(_ascii_safe_log(f"[OUTPUT] {VAULT_DIR}"))
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

shotlist = package.get("shotlist", [])
graphic_shots = []
for shot in shotlist:
    if not isinstance(shot, dict):
        continue
    if shot.get("source") == "graphic":
        graphic_shots.append(shot)

visual_adds_errors = [
    f"{shot.get('shot_id', '<unknown>')}: visual_adds is required; regenerate the storyboard."
    for shot in graphic_shots
    if not isinstance(shot.get("visual_adds"), str)
    or not shot.get("visual_adds", "").strip()
    or shot.get("visual_adds", "").strip().casefold()
    in {"none", "n/a", "na", "not applicable"}
]
if visual_adds_errors:
    print("[WARN] visual_adds missing, continuing anyway for re-render.")

print(f"Total shots: {len(shotlist)}")
print(f"Graphic shots: {len(graphic_shots)}")
print()

if not graphic_shots:
    print("[WARN] No graphic shots found")
    sys.exit(0)

# ============================================================
# CANVAS
# ============================================================
W, H = 3840, 2160
TARGET_W, TARGET_H = 1920, 1080
FPS = 24
ANIMATION_SECONDS = 4
ANIMATION_FRAMES = FPS * ANIMATION_SECONDS
BLACK = (0, 0, 0)

# Palette
GOLD = (212, 175, 55)
GOLD_LIGHT = (245, 220, 130)
GOLD_DARK = (139, 115, 35)
WHITE = (240, 240, 240)
GREY = (120, 120, 120)
GREY_DARK = (60, 60, 60)
RED = (200, 60, 60)
RED_DARK = (140, 30, 30)
GREEN = (80, 180, 100)

# ============================================================
# FONT LOADER
# ============================================================

# --- UNIVERSAL PREMIUM TEXT SANITIZER (PIL Monkeypatch) ---
try:
    from PIL import ImageDraw
    _orig_draw_text = ImageDraw.ImageDraw.text
    _orig_draw_multiline_text = ImageDraw.ImageDraw.multiline_text

    def _sanitize_draw_text(text):
        if not isinstance(text, str):
            return text
        cleaned_lines = [
            _clean_visual_text(line)
            for line in text.splitlines()
        ]
        return "\n".join(line for line in cleaned_lines if line)

    def _safe_draw_text(self, xy, text, *args, **kwargs):
        return _orig_draw_text(
            self,
            xy,
            _sanitize_draw_text(text),
            *args,
            **kwargs,
        )

    def _safe_draw_multiline_text(self, xy, text, *args, **kwargs):
        return _orig_draw_multiline_text(
            self,
            xy,
            _sanitize_draw_text(text),
            *args,
            **kwargs,
        )

    ImageDraw.ImageDraw.text = _safe_draw_text
    ImageDraw.ImageDraw.multiline_text = _safe_draw_multiline_text
    print("[08b-PATCH] ASCII-safe text sanitizer activated.")
except Exception as e:
    print(_ascii_safe_log(f"[08b-PATCH] Sanitizer failed: {e}"))
# ---------------------------------------------------------

def load_font(size, bold=True, serif=False):
    try:
        from font_utils import find_font_path
    except ImportError:
        from factory.font_utils import find_font_path

    path = find_font_path("serif" if serif else "sans", bold=bold)
    if path:
        try:
            return ImageFont.truetype(str(path), size)
        except OSError as exc:
            print(_ascii_safe_log(f"WARN: unable to load font {path}: {exc}"))
    return ImageFont.load_default()


def _clean_visual_text(value):
    if value is None or isinstance(value, bool):
        return ""
    if not isinstance(value, (str, int, float)):
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    if re.fullmatch(
        r"\s*(?:<[^>]+>|[^:]+)\s*:\s*"
        r"(?:denominator|date[_ ]range|values|labels)"
        r"(?:\s*,\s*(?:denominator|date[_ ]range|values|labels))*\s*",
        raw,
        re.IGNORECASE,
    ):
        return ""

    text = _normalize_ascii_text(raw)
    text = re.sub(r"<[^>]*>", " ", text).replace("[", " ").replace("]", " ")
    text = " ".join(text.split()).strip(" ,:;")
    normalized = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
    placeholder_words = {
        "and", "data", "date", "denominator", "field", "fields",
        "labels", "missing", "range", "required", "values",
    }
    if not normalized or normalized in {
        "none", "null", "undefined", "n a", "not available",
        "denominator date range", "date range denominator",
        "values labels", "labels values",
    }:
        return ""
    if all(word in placeholder_words for word in normalized.split()):
        return ""
    return text


def _shot_context_values(shot):
    if not isinstance(shot, dict):
        return []
    chart_data = shot.get("chart_data")
    chart_data = chart_data if isinstance(chart_data, dict) else {}
    candidates = [
        shot.get("title"),
        shot.get("title_question"),
        chart_data.get("title_question"),
        shot.get("topic"),
        shot.get("information_beat"),
        shot.get("graphic_description"),
        shot.get("description"),
        shot.get("visual_adds"),
        shot.get("mechanism"),
        shot.get("metaphor"),
        shot.get("visual_metaphor"),
    ]
    values = []
    seen = set()
    for candidate in candidates:
        text = _clean_visual_text(candidate)
        key = text.casefold()
        if text and key not in seen:
            values.append(text)
            seen.add(key)
    return values


def _shot_display_title(shot, default="DOCUMENTARY OVERVIEW"):
    values = _shot_context_values(shot)
    return values[0] if values else default


def _text_width(draw, text, font):
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0]


def _wrap_text_to_width(draw, text, font, max_width):
    max_width = max(1, int(max_width))
    lines = []
    for paragraph in _normalize_ascii_text(text).splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current_line = ""
        for word in words:
            chunks = []
            chunk = ""
            for character in word:
                candidate = chunk + character
                if chunk and _text_width(draw, candidate, font) > max_width:
                    chunks.append(chunk)
                    chunk = character
                else:
                    chunk = candidate
            if chunk:
                chunks.append(chunk)

            for chunk_index, part in enumerate(chunks):
                candidate = f"{current_line} {part}".strip()
                if current_line and _text_width(draw, candidate, font) > max_width:
                    lines.append(current_line)
                    current_line = part
                else:
                    current_line = candidate
                if chunk_index < len(chunks) - 1:
                    lines.append(current_line)
                    current_line = ""
        if current_line:
            lines.append(current_line)
    return lines or [""]


def _fit_text_block(
    draw,
    text,
    max_width,
    max_height,
    preferred_size,
    min_size=20,
    bold=True,
    serif=False,
):
    text = _clean_visual_text(text) or " "
    size = max(min_size, preferred_size)
    floor_size = min(12, min_size)
    while True:
        font = load_font(size, bold=bold, serif=serif)
        spacing = max(4, size // 5)
        lines = _wrap_text_to_width(draw, text, font, max_width)
        wrapped = "\n".join(lines)
        bbox = draw.multiline_textbbox(
            (0, 0),
            wrapped,
            font=font,
            spacing=spacing,
            align="center",
        )
        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        if width <= max_width and height <= max_height:
            return wrapped, font, bbox, spacing
        if size <= min_size:
            if size > floor_size:
                size = floor_size
                continue
            return wrapped, font, bbox, spacing
        size = max(min_size, size - 4)


def _draw_fitted_text(
    draw,
    text,
    center_x,
    top_y,
    max_width,
    max_height,
    preferred_size,
    min_size=20,
    bold=True,
    serif=False,
    fill=WHITE,
    shadow=None,
):
    wrapped, font, bbox, spacing = _fit_text_block(
        draw,
        text,
        max_width,
        max_height,
        preferred_size,
        min_size=min_size,
        bold=bold,
        serif=serif,
    )
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    x = int(center_x - width / 2 - bbox[0])
    y = int(top_y - bbox[1])
    if shadow:
        shadow_x, shadow_y, shadow_color = shadow
        draw.multiline_text(
            (x + shadow_x, y + shadow_y),
            wrapped,
            font=font,
            fill=shadow_color,
            spacing=spacing,
            align="center",
        )
    draw.multiline_text(
        (x, y),
        wrapped,
        font=font,
        fill=fill,
        spacing=spacing,
        align="center",
    )
    return top_y + height


def _derive_visual_labels(shot, count, defaults):
    if count <= 0:
        return []
    shot = shot if isinstance(shot, dict) else {}
    labels = []
    seen = set()
    generic_labels = {
        "does chart", "bar chart", "pie chart", "line chart", "area chart",
        "flow diagram", "process diagram", "source card", "chart", "graph",
        "diagram", "card",
    }
    generic_meta_phrases = re.compile(
        r"\b(?:does[\s_-]+chart|"
        r"(?:bar|pie|line|area)[\s_-]+(?:chart|graph)|"
        r"(?:flow|process|sequence)[\s_-]+diagram|"
        r"source[\s_-]+card)\b",
        re.IGNORECASE,
    )

    def add_label(value):
        label = _clean_visual_text(value)
        normalized_label = re.sub(
            r"[^a-z0-9]+", " ", label.casefold()
        ).strip()
        key = label.casefold()
        if (
            label
            and normalized_label not in generic_labels
            and key not in seen
            and len(labels) < count
        ):
            labels.append(label)
            seen.add(key)

    chart_data = shot.get("chart_data")
    containers = [
        chart_data if isinstance(chart_data, dict) else {},
        shot,
        shot.get("diagram_data", {}),
        shot.get("flow_diagram", {}),
    ]
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in ("labels", "nodes", "steps", "entities"):
            items = container.get(key)
            if isinstance(items, str):
                items = re.split(r"[|;\n]+", items)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict):
                    item = (
                        item.get("label")
                        or item.get("name")
                        or item.get("title")
                        or item.get("text")
                        or item.get("step")
                    )
                add_label(item)
                if len(labels) == count:
                    return labels

    points = shot.get("data", [])
    if isinstance(points, list):
        for point in points:
            if isinstance(point, dict):
                add_label(point.get("label") or point.get("name"))
                if len(labels) == count:
                    return labels

    for context in _shot_context_values(shot):
        context = generic_meta_phrases.sub(" ", context)
        sides = re.split(
            r"\s+(?:vs\.?|versus|compared with|compared to|against)\s+",
            context,
            flags=re.IGNORECASE,
        )
        if len(sides) > 1:
            for side in sides:
                add_label(side)
                if len(labels) == count:
                    return labels

    stop_words = {
        "about", "after", "again", "also", "and", "are", "before", "between",
        "from", "have", "into", "more", "most", "over", "that", "their",
        "there", "these", "this", "through", "under", "using", "was", "what",
        "when", "where", "which", "while", "with", "without", "would", "your",
        "the", "for", "how", "why", "who", "than", "then", "they", "them",
        "onto", "show", "shows", "reveals", "explains", "documentary",
        "visual", "graphic", "denominator", "date", "range", "values",
        "value", "labels", "label", "does", "bar", "chart", "charts",
        "graph", "graphs", "diagram", "diagrams", "source", "card", "cards",
    }
    terms = []
    seen_terms = set()
    for context in _shot_context_values(shot):
        context = generic_meta_phrases.sub(" ", context)
        for word in re.findall(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*", context):
            lowered = word.casefold()
            if lowered in stop_words or len(word) < 3 or lowered in seen_terms:
                continue
            terms.append(word)
            seen_terms.add(lowered)

    for index in range(0, len(terms), 2):
        add_label(" ".join(terms[index:index + 2]))
        if len(labels) == count:
            return labels
    for default in defaults:
        add_label(default)
        if len(labels) == count:
            break
    while len(labels) < count:
        add_label(f"STEP {len(labels) + 1}")
    return labels


def _is_generic_visual_label(value):
    normalized = re.sub(
        r"[^a-z0-9]+", " ", _clean_visual_text(value).casefold()
    ).strip()
    return normalized in {
        "does chart", "does this chart", "does this chart show",
        "what does chart show", "what does this chart show",
        "bar chart", "pie chart", "line chart", "area chart",
        "flow diagram", "process diagram", "source card", "chart",
        "graph", "diagram", "card",
    }


def _chart_series(shot, package_context=None):
    if not isinstance(shot, dict):
        return []
    explicit_metrics = _explicit_chart_metrics(shot)
    explicit_series = [
        (metric["label"], metric["value"])
        for metric in explicit_metrics
    ]
    if _valid_chart_series(explicit_series):
        return explicit_series
    if explicit_series:
        inferred = _inferred_chart_series(
            shot, package_context, allow_partial=True
        )
        if _valid_chart_series(inferred) and all(
            any(
                _metric_labels_related(explicit_label, inferred_label)
                and math.isclose(
                    float(explicit_value),
                    float(inferred_value),
                    rel_tol=1e-6,
                    abs_tol=0.01,
                )
                for inferred_label, inferred_value in inferred
            )
            for explicit_label, explicit_value in explicit_series
        ):
            return inferred
        return explicit_series
    return _inferred_chart_series(shot, package_context)


def _valid_chart_series(series):
    if len(series) < 2:
        return False
    seen_labels = set()
    for label, value in series:
        clean_label = _clean_visual_text(label)
        normalized_label = clean_label.casefold()
        if (
            not clean_label
            or _is_generic_visual_label(clean_label)
            or normalized_label in seen_labels
            or not isinstance(value, (int, float))
            or isinstance(value, bool)
        ):
            return False
        seen_labels.add(normalized_label)
        try:
            if not math.isfinite(float(value)):
                return False
        except (OverflowError, TypeError, ValueError):
            return False
    return True


# ============================================================
# DESCRIPTION PARSER
# ============================================================
def parse_desc(shot):
    """Extract structured content from LLM description."""
    desc = shot.get("graphic_description", "") or ""
    mechanism = shot.get("mechanism", "") or ""
    metaphor = (
        shot.get("metaphor", "")
        or shot.get("visual_metaphor", "")
        or ""
    )
    raw = " ".join(
        str(value).strip()
        for value in (
            desc,
            mechanism,
            metaphor,
            shot.get("information_beat", ""),
            shot.get("visual_adds", ""),
        )
        if value is not None and str(value).strip()
    )

    d = {
        "raw": raw,
        "title": _clean_visual_text(metaphor or mechanism).upper() or "CONCEPT",
        "money": [],
        "percent": [],
        "entities": [],
        "keywords": [],
        "mechanism": str(mechanism).strip(),
        "metaphor": str(metaphor).strip(),
        "visual_adds": str(shot.get("visual_adds", "")).strip(),
    }

    if not raw:
        return d

    # Money: $X billion, $XB, $50B, etc.
    money = re.findall(
        r'\$\s*\d+(?:\.\d+)?\s*(?:billion|million|trillion|B|M|T)?',
        raw, re.IGNORECASE
    )
    d["money"] = [m.strip() for m in money[:6]]

    # Percentages: 3%, 37.5%, etc.
    pct = re.findall(r'\d+(?:\.\d+)?\s*%', raw)
    d["percent"] = [p.strip() for p in pct[:8]]

    # Quoted entities
    quoted = re.findall(r'"([^"]{2,30})"', raw)
    quoted += re.findall(r"'([^']{2,30})'", raw)
    d["entities"] = quoted[:6]

    # ALL CAPS keywords
    caps = re.findall(r'\b[A-Z]{3,}(?:\s[A-Z]{2,})?\b', raw)
    d["keywords"] = list(dict.fromkeys(caps))[:8]

    return d

# ============================================================
# BACKGROUND + EFFECTS
# ============================================================
def make_background():
    """Create the required pure-black canvas for opaque MP4 graphics."""
    return Image.new("RGB", (W, H), BLACK)


def add_radial_glow(img, cx, cy, radius, color, intensity=60):
    """Add radial glow behind main element."""
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    steps = 20
    for i in range(steps, 0, -1):
        r = int(radius * i / steps)
        a = int(intensity * (1 - i / steps) ** 2)
        gdraw.ellipse(
            [cx-r, cy-r, cx+r, cy+r],
            fill=(color[0]*a//255, color[1]*a//255, color[2]*a//255)
        )
    glow = glow.filter(ImageFilter.GaussianBlur(radius // 4))
    return Image.blend(img, Image.blend(img, glow, 0.8), 0.5)


def add_film_grain(img, amount=8):
    """Add subtle noise for texture."""
    pixels = img.load()
    for _ in range(int(W * H * amount / 1000)):
        x = random.randint(0, W-1)
        y = random.randint(0, H-1)
        r, g, b = pixels[x, y]
        if (r, g, b) == BLACK:
            continue
        noise = random.randint(-15, 15)
        pixels[x, y] = (
            max(0, min(255, r + noise)),
            max(0, min(255, g + noise)),
            max(0, min(255, b + noise))
        )
    return img


def add_subtle_vignette(img):
    """Gently darken the outer frame while preserving centered graphic contrast."""
    image = img.convert("RGB")
    width, height = image.size
    mask = Image.new("L", image.size, 232)
    ImageDraw.Draw(mask).ellipse(
        (
            int(width * 0.04),
            int(height * 0.04),
            int(width * 0.96),
            int(height * 0.96),
        ),
        fill=255,
    )
    mask = mask.filter(
        ImageFilter.GaussianBlur(max(1, int(min(width, height) * 0.06)))
    )
    return Image.composite(image, Image.new("RGB", image.size, BLACK), mask)


def draw_title_banner(draw, title):
    """Draw a responsive, wrapped title within the safe frame margins."""
    title = _clean_visual_text(title) or "DOCUMENTARY OVERVIEW"
    bottom = _draw_fitted_text(
        draw,
        title,
        W // 2,
        110,
        W - 720,
        390,
        preferred_size=112,
        min_size=34,
        bold=True,
        serif=True,
        fill=GOLD,
        shadow=(4, 4, BLACK),
    )
    divider_y = min(bottom + 28, 540)
    draw.line(
        [(W // 2 - 650, divider_y), (W // 2 + 650, divider_y)],
        fill=GOLD_DARK,
        width=4,
    )
    return divider_y + 20


def draw_subtitle(draw, text, y=H - 220):
    """Draw a wrapped subtitle within the bottom safe margin."""
    text = _clean_visual_text(text)
    if not text:
        return
    height = 220
    top = min(int(y), H - 120 - height)
    top = max(80, top)
    _draw_fitted_text(
        draw,
        text,
        W // 2,
        top,
        W - 600,
        height,
        preferred_size=48,
        min_size=24,
        bold=False,
        serif=True,
        fill=WHITE,
        shadow=(2, 2, BLACK),
    )

# ============================================================
# GEN: BIG NUMBER
# ============================================================
def gen_big_number(shot):
    data = parse_desc(shot)
    img = make_background()

    number = "$0"
    if data["money"]:
        number = data["money"][0]
    elif data["percent"]:
        number = data["percent"][0]
    number = _clean_visual_text(number) or "0"

    img = add_radial_glow(img, W//2, H//2, 1400, GOLD, 80)
    draw = ImageDraw.Draw(img)
    _draw_fitted_text(
        draw,
        number,
        W // 2,
        H // 2 - 470,
        W - 420,
        780,
        preferred_size=720,
        min_size=80,
        bold=True,
        serif=True,
        fill=GOLD,
        shadow=(18, 18, BLACK),
    )
    title = data["title"] if data.get("title") != "CONCEPT" else ""
    title = _clean_visual_text(title) or _shot_display_title(shot, "KEY FIGURE")
    _draw_fitted_text(
        draw,
        title,
        W // 2,
        H // 2 + 370,
        W - 560,
        260,
        preferred_size=88,
        min_size=28,
        bold=True,
        serif=True,
        fill=WHITE,
    )

    return img

# ============================================================
# GEN: BAR CHART
# ============================================================
def format_chart_value(value, unit):
    number = f"{value:,.2f}".rstrip("0").rstrip(".")
    normalized_unit = str(unit).strip().lower()
    if normalized_unit in {"percent", "percentage", "%"}:
        return f"{number}%"
    if normalized_unit in {"usd", "dollar", "dollars"}:
        return f"${number}"
    return f"{number} {unit}".strip()


_PERCENT_WORD_VALUES = {
    "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}
_PERCENT_WORD_PATTERN = (
    r"zero|oh|one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|point|and"
)


def _parse_percent_words(phrase):
    tokens = re.findall(r"[a-z]+", phrase.casefold().replace("-", " "))
    if not tokens:
        return None

    def parse_integer(integer_tokens):
        value = 0
        current = 0
        for token in integer_tokens:
            if token == "and":
                continue
            if token in _PERCENT_WORD_VALUES:
                current += _PERCENT_WORD_VALUES[token]
            elif token == "hundred":
                current = max(1, current) * 100
            else:
                return None
        return value + current

    if "point" not in tokens:
        parsed = parse_integer(tokens)
        return float(parsed) if parsed is not None else None

    point_index = tokens.index("point")
    whole = parse_integer(tokens[:point_index])
    fraction_tokens = tokens[point_index + 1:]
    if whole is None or not fraction_tokens:
        return None
    if all(
        token in _PERCENT_WORD_VALUES and _PERCENT_WORD_VALUES[token] < 10
        for token in fraction_tokens
    ):
        fraction = float("0." + "".join(
            str(_PERCENT_WORD_VALUES[token]) for token in fraction_tokens
        ))
    else:
        fraction_value = parse_integer(fraction_tokens)
        if fraction_value is None:
            return None
        fraction = float(f"0.{int(fraction_value)}")
    return float(whole) + fraction


def _extract_percentage_claims(text):
    claims = []
    occupied = []
    for match in re.finditer(r"(?P<number>\d+(?:\.\d+)?)\s*(?:%|\bpercent\b)", text, re.IGNORECASE):
        claims.append({
            "value": float(match.group("number")),
            "text": match.group(0),
            "start": match.start(),
            "end": match.end(),
        })
        occupied.append(match.span())

    word_pattern = re.compile(
        rf"\b(?P<number>(?:{_PERCENT_WORD_PATTERN})(?:[\s-]+(?:{_PERCENT_WORD_PATTERN})){{0,8}})\s+\bpercent\b",
        re.IGNORECASE,
    )
    for match in word_pattern.finditer(text):
        if any(match.start() < end and match.end() > start for start, end in occupied):
            continue
        value = _parse_percent_words(match.group("number"))
        if value is not None:
            claims.append({
                "value": value,
                "text": match.group(0),
                "start": match.start(),
                "end": match.end(),
            })
    return sorted(claims, key=lambda claim: claim["start"])


_AMOUNT_SCALE_FACTORS = {
    "thousand": 1_000,
    "k": 1_000,
    "million": 1_000_000,
    "m": 1_000_000,
    "billion": 1_000_000_000,
    "b": 1_000_000_000,
    "trillion": 1_000_000_000_000,
    "t": 1_000_000_000_000,
}
_FACT_GENERIC_TERMS = {
    "about", "after", "all", "amount", "an", "and", "are", "as", "at",
    "bar", "based", "before", "between", "but", "by", "can", "card",
    "chart", "data", "date", "denominator", "description", "does",
    "documentary", "estate", "federal", "figure", "for", "from",
    "graphic", "graph", "government", "have", "how", "in", "into",
    "is", "it", "its", "label", "labels", "less", "more", "of", "on",
    "or", "over", "percent", "range", "reported", "show", "showing",
    "source", "state", "states", "tax", "than", "the", "their", "these",
    "this", "through", "to", "total", "u", "united", "us", "value",
    "values", "was", "were", "what", "which", "while", "with", "without",
}
_UNIQUE_TOPIC_TERMS = {"grat", "idgt", "qprt", "stepup"}


def _iter_visual_text_values(value):
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield str(value)
    elif isinstance(value, dict):
        for nested_value in value.values():
            yield from _iter_visual_text_values(nested_value)
    elif isinstance(value, (list, tuple)):
        for nested_value in value:
            yield from _iter_visual_text_values(nested_value)


def _shot_fact_texts(shot):
    if not isinstance(shot, dict):
        return []
    values = []
    seen = set()
    for key in (
        "title", "title_question", "topic", "information_beat",
        "graphic_description", "description", "visual_adds", "mechanism",
        "metaphor", "visual_metaphor", "visual_text", "chart_source",
        "data_source", "chart_data", "source_card", "data", "labels",
        "values", "steps", "nodes", "entities", "diagram_data",
        "flow_diagram", "visual_spec",
    ):
        for candidate in _iter_visual_text_values(shot.get(key)):
            text = _clean_visual_text(candidate)
            normalized = text.casefold()
            if text and normalized not in seen:
                values.append(text)
                seen.add(normalized)
    return values


def _package_document(package_context=None):
    if isinstance(package_context, dict):
        return package_context
    loaded_package = globals().get("package")
    return loaded_package if isinstance(loaded_package, dict) else {}


def _truth_ledger_entries(package_context=None):
    package_data = _package_document(package_context)
    research = package_data.get("research")
    research = research if isinstance(research, dict) else {}
    entries = research.get("truth_ledger")
    if not isinstance(entries, list):
        entries = package_data.get("truth_ledger")
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _shot_source_ids(shot):
    if not isinstance(shot, dict):
        return set()
    ids = set()
    containers = (
        shot,
        shot.get("chart_data"),
        shot.get("source_card"),
    )
    for container in containers:
        if not isinstance(container, dict):
            continue
        source_id = _clean_visual_text(container.get("source_id"))
        if re.fullmatch(r"SRC-[A-Za-z0-9-]+", source_id, re.IGNORECASE):
            ids.add(source_id.casefold())
    return ids


def _semantic_fact_tokens(text):
    tokens = set()
    for token in re.findall(r"[a-z0-9]+", _normalize_ascii_text(text).casefold()):
        if token.isdigit() or token in _FACT_GENERIC_TERMS or len(token) < 3:
            continue
        if token.endswith("ies") and len(token) > 5:
            token = token[:-3] + "y"
        elif token.endswith("s") and len(token) > 4:
            token = token[:-1]
        tokens.add(token)
    return tokens


def _related_truth_ledger_entries(shot, package_context=None):
    query = _semantic_fact_tokens(" ".join(_shot_fact_texts(shot)))
    if not query:
        return []
    source_ids = _shot_source_ids(shot)
    matches = []
    for entry in _truth_ledger_entries(package_context):
        text = " ".join(
            _clean_visual_text(entry.get(key))
            for key in ("claim", "context")
            if _clean_visual_text(entry.get(key))
        )
        entry_tokens = _semantic_fact_tokens(text)
        overlap = query & entry_tokens
        specific_overlap = overlap - {"estate", "tax", "federal", "government"}
        entry_id = _clean_visual_text(entry.get("source_id")).casefold()
        source_match = entry_id in source_ids
        unique_topic_match = bool(specific_overlap & _UNIQUE_TOPIC_TERMS)
        if not specific_overlap or (
            len(overlap) < 2 and not source_match and not unique_topic_match
        ):
            continue
        if (
            len(specific_overlap) < 2
            and not source_match
            and not unique_topic_match
        ):
            continue
        try:
            source_tier = float(
                entry.get("source_tier", entry.get("tier", 9))
            )
        except (TypeError, ValueError):
            source_tier = 9
        confidence = str(entry.get("confidence", "")).casefold()
        rank = (
            int(confidence == "high"),
            -source_tier,
            len(specific_overlap),
            len(overlap),
            int(source_match),
        )
        matches.append((rank, entry))
    matches.sort(key=lambda item: item[0], reverse=True)
    return [entry for _, entry in matches[:3]]


def _ledger_entry_by_source_id(source_id, package_context=None):
    source_id = _clean_visual_text(source_id).casefold()
    if not source_id:
        return None
    for entry in _truth_ledger_entries(package_context):
        if _clean_visual_text(entry.get("source_id")).casefold() == source_id:
            return entry
    return None


def _relevant_package_texts(shot, package_context=None):
    package_data = _package_document(package_context)
    research = package_data.get("research")
    research = research if isinstance(research, dict) else {}
    script = package_data.get("script")
    script = script if isinstance(script, dict) else {}
    query = _semantic_fact_tokens(" ".join(_shot_fact_texts(shot)))
    if not query:
        return []
    candidates = []
    for key in (
        "topic", "central_question", "central_contradiction",
        "core_revelation", "wealth_mechanism", "key_statistics",
        "real_examples",
    ):
        candidates.extend(_iter_visual_text_values(
            research.get(key, package_data.get(key))
        ))
    candidates.extend(_iter_visual_text_values(package_data.get("topic")))
    candidates.extend(_iter_visual_text_values(script.get("full_text")))
    ranked = []
    seen = set()
    for candidate in candidates:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", candidate):
            text = _clean_visual_text(sentence)
            normalized = text.casefold()
            if not text or normalized in seen:
                continue
            overlap = query & _semantic_fact_tokens(text)
            specific_overlap = overlap - {"estate", "tax", "federal", "government"}
            if len(specific_overlap) < 2:
                continue
            seen.add(normalized)
            ranked.append((len(specific_overlap), text))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [text for _, text in ranked[:5]]


def _visual_context_texts(shot, package_context=None):
    values = list(_shot_fact_texts(shot))
    for entry in _related_truth_ledger_entries(shot, package_context):
        values.extend(
            _clean_visual_text(entry.get(key))
            for key in ("claim", "context")
            if _clean_visual_text(entry.get(key))
        )
    values.extend(_relevant_package_texts(shot, package_context))
    return list(dict.fromkeys(value for value in values if value))


def _metric_label_near(text, start, end, unit):
    context = text[max(0, start - 100):min(len(text), end + 80)]
    lowered = context.casefold()
    if "estate" in lowered and "tax" in lowered and "revenue" in lowered:
        return "Estate tax revenue"
    if "federal" in lowered and "revenue" in lowered and unit == "%":
        return "Share of federal revenue"
    if "individual" in lowered and (
        "exemption" in lowered or "threshold" in lowered
    ):
        return "Individual exemption"
    if "married" in lowered and "couple" in lowered and "exemption" in lowered:
        return "Married-couple exemption"
    if "valuation" in lowered and (
        "discount" in lowered or "marketability" in lowered
    ):
        return "Valuation discount"

    left = text[max(0, start - 75):start]
    right = text[end:min(len(text), end + 60)]
    label_context = re.split(
        r"[,;:.!?()\n]|\b(?:while|whereas|versus|vs\.?|but|which|that)\b",
        left,
        flags=re.IGNORECASE,
    )[-1]
    label_context += " " + re.split(
        r"[,;:.!?()\n]|\b(?:while|whereas|versus|vs\.?|but|which|that)\b",
        right,
        flags=re.IGNORECASE,
    )[0]
    ignored = _FACT_GENERIC_TERMS | {
        "approximately", "around", "annually", "be", "close", "dollar",
        "dollars", "nearly", "only", "raised", "represent", "representing",
        "representative", "year", "yearly",
    }
    terms = [
        token
        for token in re.findall(r"[A-Za-z][A-Za-z'-]*", label_context)
        if token.casefold() not in ignored and len(token) > 2
    ]
    if terms:
        return " ".join(terms[-5:]).strip().title()
    return "Reported figure"


def _format_metric_value(value, unit):
    number = float(value)
    normalized_unit = str(unit).strip().casefold()
    if normalized_unit in {"usd", "dollar", "dollars"}:
        for factor, suffix in (
            (1_000_000_000_000, "T"),
            (1_000_000_000, "B"),
            (1_000_000, "M"),
            (1_000, "K"),
        ):
            if abs(number) >= factor:
                compact = f"{number / factor:,.2f}".rstrip("0").rstrip(".")
                return f"${compact}{suffix}"
        return f"${number:,.2f}".rstrip("0").rstrip(".")
    compact = f"{number:,.2f}".rstrip("0").rstrip(".")
    if normalized_unit in {"percent", "percentage", "%"}:
        return f"{compact}%"
    return f"{compact} {unit}".strip()


def _parse_chart_value(value, unit_hint=""):
    if isinstance(value, bool) or value is None:
        return None, ""
    if isinstance(value, (int, float)):
        number = float(value)
        return (number, unit_hint) if math.isfinite(number) else (None, "")
    text = _normalize_ascii_text(str(value)).strip()
    if not text:
        return None, ""
    facts = _extract_metric_facts_from_text(text)
    if facts:
        return facts[0]["value"], facts[0]["unit"]
    numeric = re.fullmatch(r"\s*[-+]?\d[\d,]*(?:\.\d+)?\s*", text)
    if numeric:
        try:
            number = float(numeric.group(0).replace(",", ""))
        except ValueError:
            return None, ""
        return (number, unit_hint) if math.isfinite(number) else (None, "")
    return None, ""


def _extract_metric_facts_from_text(text, source_entry=None):
    text = _normalize_ascii_text(text)
    if not text:
        return []
    facts = []
    occupied = []
    source = _clean_visual_text(
        source_entry.get("source") if isinstance(source_entry, dict) else ""
    )
    source_id = _clean_visual_text(
        source_entry.get("source_id") if isinstance(source_entry, dict) else ""
    )
    date = _clean_visual_text(
        source_entry.get("date") if isinstance(source_entry, dict) else ""
    )
    source_tier = _clean_visual_text(
        source_entry.get("source_tier", source_entry.get("tier", ""))
        if isinstance(source_entry, dict) else ""
    )

    def add_fact(value, unit, start, end, display=None, low=None, high=None):
        label = _metric_label_near(text, start, end, unit)
        fact = {
            "label": label,
            "value": float(value),
            "unit": unit,
            "display": display or _format_metric_value(value, unit),
            "range": low is not None and high is not None,
            "low": low,
            "high": high,
            "source": source,
            "source_id": source_id,
            "date": date,
            "source_tier": source_tier,
            "origin": "ledger" if source_entry else "text",
            "_position": start,
        }
        facts.append(fact)
        occupied.append((start, end))

    range_pattern = re.compile(
        r"(?P<low>\d+(?:\.\d+)?|(?:"
        + _PERCENT_WORD_PATTERN
        + r")(?:[\s-]+(?:"
        + _PERCENT_WORD_PATTERN
        + r")){0,4})\s*%?\s*(?:-|to|through)\s*"
        r"(?P<high>\d+(?:\.\d+)?|(?:"
        + _PERCENT_WORD_PATTERN
        + r")(?:[\s-]+(?:"
        + _PERCENT_WORD_PATTERN
        + r")){0,4})\s*(?:%|\bpercent\b)",
        re.IGNORECASE,
    )
    for match in range_pattern.finditer(text):
        low_text = match.group("low")
        high_text = match.group("high")
        low = (
            float(low_text)
            if re.fullmatch(r"\d+(?:\.\d+)?", low_text)
            else _parse_percent_words(low_text)
        )
        high = (
            float(high_text)
            if re.fullmatch(r"\d+(?:\.\d+)?", high_text)
            else _parse_percent_words(high_text)
        )
        if low is None or high is None:
            continue
        if not math.isfinite(low) or not math.isfinite(high):
            continue
        add_fact(
            high,
            "%",
            match.start(),
            match.end(),
            display=f"{_format_metric_value(low, '%')[:-1]}-"
                    f"{_format_metric_value(high, '%')}",
            low=low,
            high=high,
        )

    for claim in _extract_percentage_claims(text):
        if any(
            claim["start"] < end and claim["end"] > start
            for start, end in occupied
        ):
            continue
        prefix = text[max(0, claim["start"] - 24):claim["start"]].casefold()
        value_display = _format_metric_value(claim["value"], "%")
        if re.search(r"\b(?:less than|under|below)\s*$", prefix):
            value_display = "<" + value_display
        elif re.search(r"\b(?:more than|over|above|exceeding)\s*$", prefix):
            value_display = ">" + value_display
        add_fact(
            claim["value"],
            "%",
            claim["start"],
            claim["end"],
            display=value_display,
        )

    amount_patterns = (
        re.compile(
            r"(?P<currency>US\$|USD|\$)\s*"
            r"(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
            r"(?P<scale>trillion|billion|million|thousand|[kmbt])?\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
            r"(?P<scale>trillion|billion|million|thousand|[kmbt])\s*"
            r"(?:dollars?|USD)\b",
            re.IGNORECASE,
        ),
    )
    for pattern in amount_patterns:
        for match in pattern.finditer(text):
            if any(
                match.start() < end and match.end() > start
                for start, end in occupied
            ):
                continue
            try:
                number = float(match.group("number").replace(",", ""))
            except ValueError:
                continue
            scale = (match.group("scale") or "").casefold()
            value = number * _AMOUNT_SCALE_FACTORS.get(scale, 1)
            if math.isfinite(value):
                add_fact(
                    value,
                    "USD",
                    match.start(),
                    match.end(),
                    display=_format_metric_value(value, "USD"),
                )

    word_amount_pattern = re.compile(
        rf"\b(?P<number>(?:{_PERCENT_WORD_PATTERN})"
        rf"(?:[\s-]+(?:{_PERCENT_WORD_PATTERN})){{0,8}})\s+"
        r"(?P<scale>thousand|million|billion|trillion)\s+dollars?\b",
        re.IGNORECASE,
    )
    for match in word_amount_pattern.finditer(text):
        if any(
            match.start() < end and match.end() > start
            for start, end in occupied
        ):
            continue
        number = _parse_percent_words(match.group("number"))
        scale = _AMOUNT_SCALE_FACTORS.get(match.group("scale").casefold())
        if number is not None and scale is not None:
            value = number * scale
            if math.isfinite(value):
                add_fact(
                    value,
                    "USD",
                    match.start(),
                    match.end(),
                    display=_format_metric_value(value, "USD"),
                )
    facts.sort(key=lambda fact: fact["_position"])
    for fact in facts:
        fact.pop("_position", None)
    return facts


def _explicit_chart_metrics(shot):
    if not isinstance(shot, dict):
        return []
    chart_data = shot.get("chart_data")
    chart_data = chart_data if isinstance(chart_data, dict) else {}
    candidates = []
    for priority, container in enumerate(
        (shot, chart_data)
    ):
        data_points = container.get("data")
        if isinstance(data_points, list):
            metrics = []
            for index, point in enumerate(data_points):
                if not isinstance(point, dict):
                    continue
                label = (
                    point.get("label") or point.get("name")
                    or point.get("title") or point.get("text")
                )
                value, unit = _parse_chart_value(
                    point.get("value", point.get("amount")),
                    container.get("unit") or shot.get("unit", ""),
                )
                if value is None:
                    continue
                label = _clean_visual_text(label)
                if not label or _is_generic_visual_label(label):
                    label = f"Reported value {index + 1}"
                metrics.append({
                    "label": label,
                    "value": value,
                    "unit": unit or _clean_visual_text(
                        container.get("unit") or shot.get("unit")
                    ),
                    "display": _format_metric_value(
                        value,
                        unit or container.get("unit") or shot.get("unit", ""),
                    ),
                    "range": False,
                    "low": None,
                    "high": None,
                    "source": _clean_visual_text(
                        container.get("source") or shot.get("chart_source")
                    ),
                    "source_id": _clean_visual_text(container.get("source_id")),
                    "date": _clean_visual_text(
                        container.get("date_range") or shot.get("date_range")
                    ),
                    "source_tier": "",
                    "origin": "structured",
                })
            if metrics:
                candidates.append((len(metrics), -priority, metrics))

        labels = container.get("labels")
        values = container.get("values")
        if isinstance(values, list):
            raw_labels = labels if isinstance(labels, list) else []
            derived_labels = _derive_visual_labels(
                shot,
                len(values),
                tuple(f"Reported value {index + 1}" for index in range(len(values))),
            )
            metrics = []
            for index, value in enumerate(values):
                parsed_value, unit = _parse_chart_value(
                    value,
                    container.get("unit") or shot.get("unit", ""),
                )
                if parsed_value is None:
                    continue
                label = (
                    raw_labels[index]
                    if index < len(raw_labels)
                    else derived_labels[index]
                )
                label = _clean_visual_text(label)
                if not label or _is_generic_visual_label(label):
                    label = derived_labels[index]
                unit = unit or _clean_visual_text(
                    container.get("unit") or shot.get("unit")
                )
                metrics.append({
                    "label": label,
                    "value": parsed_value,
                    "unit": unit,
                    "display": _format_metric_value(parsed_value, unit),
                    "range": False,
                    "low": None,
                    "high": None,
                    "source": _clean_visual_text(
                        container.get("source") or shot.get("chart_source")
                    ),
                    "source_id": _clean_visual_text(container.get("source_id")),
                    "date": _clean_visual_text(
                        container.get("date_range") or shot.get("date_range")
                    ),
                    "source_tier": "",
                    "origin": "structured",
                })
            if metrics:
                candidates.append((len(metrics), -priority, metrics))
    if not candidates:
        return []
    return max(candidates, key=lambda candidate: candidate[:2])[2]


def _metric_labels_related(left, right):
    left_tokens = _semantic_fact_tokens(str(left))
    right_tokens = _semantic_fact_tokens(str(right))
    generic_labels = {"revenue", "rate", "amount", "value", "figure"}
    if not left_tokens or not right_tokens:
        return False
    overlap = left_tokens & right_tokens
    if not overlap or overlap & generic_labels:
        return False
    return len(overlap) >= 1 if min(len(left_tokens), len(right_tokens)) == 1 else (
        len(overlap) >= 2
    )


def _structured_chart_conflicts_with_ledger(shot, package_context=None):
    structured = _explicit_chart_metrics(shot)
    related_entries = _related_truth_ledger_entries(shot, package_context)
    if not structured or not related_entries:
        return False
    entry = related_entries[0]
    ledger_facts = []
    for key in ("claim", "context"):
        ledger_facts.extend(
            _extract_metric_facts_from_text(
                _clean_visual_text(entry.get(key)), entry
            )
        )
    for structured_fact in structured:
        for ledger_fact in ledger_facts:
            if (
                _metric_labels_related(
                    structured_fact.get("label"), ledger_fact.get("label")
                )
                and not math.isclose(
                    float(structured_fact["value"]),
                    float(ledger_fact["value"]),
                    rel_tol=1e-6,
                    abs_tol=0.01,
                )
            ):
                return True
    return False


def _metric_facts_for_shot(shot, package_context=None):
    if not isinstance(shot, dict):
        return []
    structured = _explicit_chart_metrics(shot)
    related_entries = _related_truth_ledger_entries(shot, package_context)
    ledger_facts = []
    if related_entries:
        entry = related_entries[0]
        for key in ("claim", "context"):
            text = _clean_visual_text(entry.get(key))
            ledger_facts.extend(
                _extract_metric_facts_from_text(text, entry)
            )
    text_facts = ledger_facts
    if not ledger_facts:
        text_facts = []
        texts = _shot_fact_texts(shot) + _relevant_package_texts(
            shot, package_context
        )
        for text in dict.fromkeys(texts):
            text_facts.extend(_extract_metric_facts_from_text(text))

    if structured and ledger_facts:
        usable_ledger_facts = []
        for ledger_fact in ledger_facts:
            matching_structured = [
                structured_fact
                for structured_fact in structured
                if _metric_labels_related(
                    structured_fact.get("label"), ledger_fact.get("label")
                )
            ]
            if matching_structured:
                matching_fact = matching_structured[0]
                if math.isclose(
                    float(matching_fact["value"]),
                    float(ledger_fact["value"]),
                    rel_tol=1e-6,
                    abs_tol=0.01,
                ):
                    for field in ("source", "source_id", "date", "source_tier"):
                        if ledger_fact.get(field) and not matching_fact.get(field):
                            matching_fact[field] = ledger_fact[field]
                continue
            usable_ledger_facts.append(ledger_fact)
        ledger_facts = usable_ledger_facts
        text_facts = ledger_facts

    facts = []
    seen = {}
    for fact in structured + text_facts:
        key = (
            fact.get("unit", "").casefold(),
            round(float(fact.get("value", 0)), 6),
            fact.get("range", False),
            round(float(fact.get("low") or 0), 6),
            round(float(fact.get("high") or 0), 6),
            fact.get("label", "").casefold(),
        )
        if key in seen:
            existing = seen[key]
            for field in ("source", "source_id", "date", "source_tier"):
                if fact.get(field) and not existing.get(field):
                    existing[field] = fact[field]
            continue
        copied_fact = dict(fact)
        facts.append(copied_fact)
        seen[key] = copied_fact
    return facts


def _inferred_chart_series(
    shot, package_context=None, allow_partial=False
):
    if _explicit_chart_metrics(shot) and not allow_partial:
        return []
    if allow_partial and _structured_chart_conflicts_with_ledger(
        shot, package_context
    ):
        return []
    groups = {}
    for fact in _metric_facts_for_shot(shot, package_context):
        if (
            fact.get("range")
            or _is_generic_visual_label(fact.get("label"))
            or (allow_partial and fact.get("origin") == "text")
        ):
            continue
        unit = fact.get("unit", "")
        groups.setdefault(unit.casefold(), []).append(
            (fact.get("label"), fact.get("value"))
        )
    for series in groups.values():
        if _valid_chart_series(series):
            return series
    return []


def _extract_date_labels(texts):
    dates = []
    seen = set()
    patterns = (
        r"\b(?:18|19|20|21)\d{2}\s*(?:-|to|through)\s*(?:18|19|20|21)\d{2}\b",
        r"\b\d{1,2}[/-]\d{1,2}[/-](?:18|19|20|21)\d{2}\b",
        r"\b(?:January|February|March|April|May|June|July|August|"
        r"September|October|November|December)\s+\d{1,2},?\s+"
        r"(?:18|19|20|21)\d{2}\b",
        r"\b(?:18|19|20|21)\d{2}\b",
    )
    for text in texts:
        normalized = _normalize_ascii_text(str(text))
        occupied = []
        for pattern in patterns:
            for match in re.finditer(pattern, normalized, re.IGNORECASE):
                if any(
                    match.start() < end and match.end() > start
                    for start, end in occupied
                ):
                    continue
                value = _clean_visual_text(match.group(0))
                if value and value.casefold() not in seen:
                    dates.append(value)
                    seen.add(value.casefold())
                occupied.append(match.span())
    return dates


def _extract_named_entities(texts):
    entities = []
    seen = set()
    generic = {
        "A", "An", "And", "Bar", "Chart", "Data", "Diagram",
        "Documentary", "Estate", "Federal", "Flow", "Graphic",
        "Graph", "Source", "Tax", "The", "Visual",
    }
    for text in texts:
        normalized = _normalize_ascii_text(str(text))
        candidates = []
        candidates.extend(re.findall(r'"([^"]{2,60})"', normalized))
        candidates.extend(re.findall(r"'([^']{2,60})'", normalized))
        candidates.extend(
            re.findall(r"\b[A-Z]{2,}(?:-[A-Z0-9]+)*\b", normalized)
        )
        candidates.extend(
            re.findall(
                r"\b[A-Z][a-z]+(?:[ -][A-Z][a-z]+){1,4}\b",
                normalized,
            )
        )
        for candidate in candidates:
            entity = _clean_visual_text(candidate).strip()
            if (
                not entity
                or entity in generic
                or re.fullmatch(r"SRC-[A-Z0-9-]+", entity, re.IGNORECASE)
                or entity.casefold() in seen
                or _is_generic_visual_label(entity)
            ):
                continue
            entities.append(entity)
            seen.add(entity.casefold())
    return entities


def _extract_flow_steps(shot, count=4, package_context=None):
    if not isinstance(shot, dict):
        return []
    containers = (
        shot.get("chart_data"),
        shot,
        shot.get("diagram_data"),
        shot.get("flow_diagram"),
    )
    explicit = []
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in ("steps", "nodes", "entities", "labels"):
            items = container.get(key)
            if isinstance(items, str):
                items = re.split(r"[|;\n]+", items)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict):
                    item = (
                        item.get("label") or item.get("name")
                        or item.get("title") or item.get("text")
                        or item.get("step")
                    )
                label = _clean_visual_text(item)
                if label and not _is_generic_visual_label(label):
                    explicit.append(label)
    if len(explicit) >= 2:
        return list(dict.fromkeys(explicit))[:count]

    raw_texts = []
    for key in (
        "graphic_description", "description", "visual_adds",
        "information_beat", "visual_metaphor", "mechanism",
    ):
        raw_texts.extend(_iter_visual_text_values(shot.get(key)))
    for entry in _related_truth_ledger_entries(shot, package_context):
        raw_texts.extend(
            _clean_visual_text(entry.get(key))
            for key in ("claim", "context")
            if _clean_visual_text(entry.get(key))
        )

    steps = []
    seen = set()

    def add_step(value):
        label = _clean_visual_text(value)
        if (
            label
            and not _is_generic_visual_label(label)
            and label.casefold() not in seen
            and len(steps) < count
        ):
            steps.append(label)
            seen.add(label.casefold())

    for text in raw_texts:
        arrow_parts = re.split(r"\s*(?:->|=>|→|➜|⟶|≫)\s*", text)
        if len(arrow_parts) > 2:
            for part in arrow_parts:
                add_step(part)
            if len(steps) >= 2:
                return steps

    step_marker = re.compile(
        r"\b(?:step|stage)\s*\d+\s*[:.)-]\s*", re.IGNORECASE
    )
    for text in raw_texts:
        markers = list(step_marker.finditer(text))
        if len(markers) < 2:
            continue
        for index, marker in enumerate(markers):
            end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
            add_step(text[marker.end():end])
        if len(steps) >= 2:
            return steps

    directional = re.compile(
        r"\b(?:from|to|back|enter|enters|transfer|transfers|"
        r"pass|passes|return|returns|retain|retains|flow|flows)\b",
        re.IGNORECASE,
    )
    for text in raw_texts:
        clauses = re.split(r";|,\s*(?:and\s+)?|\bthen\b", text, flags=re.IGNORECASE)
        for clause in clauses:
            if not directional.search(clause):
                continue
            route = re.search(
                r"\bfrom\s+(?P<source>.+?)\s+"
                r"(?:(?:back|through)\s+)?to\s+(?P<target>.+?)"
                r"(?=\s*(?:\(|,|;|\.|\blabeled\b|\blabelled\b|"
                r"\brepresenting\b|$))",
                clause,
                re.IGNORECASE,
            )
            if route:
                source = re.sub(
                    r"^(?:the|a|an)\s+", "", route.group("source").strip(),
                    flags=re.IGNORECASE,
                )
                source = re.sub(
                    r"\s+(?:back|through)$", "", source,
                    flags=re.IGNORECASE,
                ).strip()
                target = re.sub(
                    r"^(?:the|a|an)\s+", "", route.group("target").strip(),
                    flags=re.IGNORECASE,
                ).strip()
                suffix_match = re.search(
                    r"\blabeled?\s+[\"']?([^\"')]+)",
                    clause,
                    re.IGNORECASE,
                )
                suffix = (
                    suffix_match.group(1).strip()
                    if suffix_match else ""
                )
                if not suffix:
                    suffix_match = re.search(
                        r"\brepresenting\s+(.+?)(?:[,;.]|$)",
                        clause,
                        re.IGNORECASE,
                    )
                    suffix = (
                        suffix_match.group(1).strip()
                        if suffix_match else ""
                    )
                suffix = re.sub(
                    r"^(?:the|a|an)\s+", "", suffix,
                    flags=re.IGNORECASE,
                )
                add_step(
                    " to ".join(part for part in (source, target) if part)
                    + (f" - {suffix}" if suffix else "")
                )
                continue
            cleaned = re.sub(
                r"\b(?:a|an|the|and|arrows?|arrow|diagram|flow|"
                r"showing|labeled?|labelled|representing|provides?)\b",
                " ",
                clause,
                flags=re.IGNORECASE,
            )
            add_step(cleaned)
        if len(steps) >= 2:
            return steps

    entities = _extract_named_entities(_visual_context_texts(
        shot, package_context
    ))
    for entity in entities:
        add_step(entity)
    if len(steps) >= 2:
        return steps
    return _derive_visual_labels(
        shot,
        count,
        ("CONTEXT", "KEY FACTOR", "ACTION", "OUTCOME"),
    )


def _source_card_fields(shot, package_context=None):
    shot = shot if isinstance(shot, dict) else {}
    card = shot.get("source_card")
    card = card if isinstance(card, dict) else {}
    chart_data = shot.get("chart_data")
    chart_data = chart_data if isinstance(chart_data, dict) else {}
    source_id = (
        card.get("source_id")
        or chart_data.get("source_id")
        or shot.get("source_id")
    )
    entry = _ledger_entry_by_source_id(source_id, package_context)
    if entry is None:
        related = _related_truth_ledger_entries(shot, package_context)
        entry = related[0] if related else None

    claim = _clean_visual_text(
        (entry or {}).get("claim") or card.get("claim")
    )
    if not claim:
        for key in ("information_beat", "graphic_description", "description"):
            candidate = _clean_visual_text(shot.get(key))
            if candidate and not _is_generic_visual_label(candidate):
                claim = candidate
                break

    source = _clean_visual_text(
        (entry or {}).get("source")
        or card.get("source")
        or chart_data.get("source")
        or shot.get("chart_source")
        or shot.get("data_source")
    )
    if source_id and source.casefold() == _clean_visual_text(source_id).casefold():
        source = ""
    date = _clean_visual_text(
        (entry or {}).get("date")
        or card.get("date")
        or chart_data.get("date_range")
        or shot.get("date_range")
    )
    if not date:
        dates = _extract_date_labels(_shot_fact_texts(shot))
        date = dates[0] if dates else ""
    source_tier = _clean_visual_text(
        (entry or {}).get("source_tier", (entry or {}).get("tier", ""))
        or card.get("source_tier")
    )
    return {
        "claim": claim,
        "source": source,
        "date": date,
        "source_tier": source_tier,
        "source_id": _clean_visual_text(source_id),
    }


def _normalize_chart_match_text(text):
    normalized = str(text).casefold()
    for tens, base in (
        ("twenty", 20), ("thirty", 30), ("forty", 40), ("fifty", 50),
        ("sixty", 60), ("seventy", 70), ("eighty", 80), ("ninety", 90),
    ):
        for word, value in _PERCENT_WORD_VALUES.items():
            if 1 <= value <= 9:
                normalized = re.sub(
                    rf"\b{tens}[\s-]+{word}\b",
                    str(base + value),
                    normalized,
                )
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", normalized)).strip()


def _chart_label_matches_text(label, text):
    normalized_label = _normalize_chart_match_text(label)
    normalized_text = _normalize_chart_match_text(text)
    if not normalized_label:
        return False
    if normalized_label in normalized_text:
        return True
    stop_words = {"a", "an", "the", "of", "and", "for", "to", "vs", "versus"}
    label_terms = {
        token[:-1] if token.endswith("s") and len(token) > 4 else token
        for token in normalized_label.split()
        if token not in stop_words
    }
    text_terms = {
        token[:-1] if token.endswith("s") and len(token) > 4 else token
        for token in normalized_text.split()
    }
    required = 1 if len(label_terms) == 1 else min(2, len(label_terms))
    return len(label_terms & text_terms) >= required


def _chart_claim_context(text, claim):
    sentence_matches = [
        match for match in re.finditer(r".*?(?:[.!?](?=\s|$)|$)", text, re.DOTALL)
        if match.group(0).strip()
    ]
    sentence_match = next(
        (
            match for match in sentence_matches
            if match.start() <= claim["start"] < match.end()
        ),
        None,
    )
    if sentence_match is None:
        return ""

    sentence = sentence_match.group(0)
    local_claim_start = claim["start"] - sentence_match.start()
    separators = re.compile(
        r"\b(?:and|while|whereas|versus|vs\.?|but|compared with|compared to)\b",
        re.IGNORECASE,
    )
    left = 0
    right = len(sentence)
    for match in separators.finditer(sentence):
        if match.end() <= local_claim_start:
            left = match.end()
        elif match.start() > local_claim_start:
            right = match.start()
            break
    return sentence[left:right]


def _force_narration_to_chart(narration, chart_value, label=None):
    """Replace the closest narrated number, percentage, or dollar value."""
    if not isinstance(narration, str):
        return narration
    claims = _extract_percentage_claims(narration)
    if label:
        matching_claims = [
            claim for claim in claims
            if _chart_label_matches_text(label, _chart_claim_context(narration, claim))
        ]
        if matching_claims:
            claims = matching_claims
    if not claims:
        occupied = []
        for match in re.finditer(
            r"\$\s*(?P<number>\d+(?:\.\d+)?)"
            r"|(?P<plain>\d+(?:\.\d+)?)(?:\s*(?:dollars?|USD))?",
            narration,
            re.IGNORECASE,
        ):
            number_text = match.group("number") or match.group("plain")
            claims.append({
                "value": float(number_text),
                "text": match.group(0),
                "start": match.start(),
                "end": match.end(),
            })
            occupied.append(match.span())
        word_money_pattern = re.compile(
            rf"\b(?P<number>(?:{_PERCENT_WORD_PATTERN})"
            rf"(?:[\s-]+(?:{_PERCENT_WORD_PATTERN})){{0,8}})\s+dollars?\b",
            re.IGNORECASE,
        )
        for match in word_money_pattern.finditer(narration):
            if any(match.start() < end and match.end() > start for start, end in occupied):
                continue
            value = _parse_percent_words(match.group("number"))
            if value is not None:
                claims.append({
                    "value": value,
                    "text": match.group(0),
                    "start": match.start(),
                    "end": match.end(),
                })
    if not claims:
        return narration

    claim = min(claims, key=lambda item: abs(item["value"] - float(chart_value)))
    if "%" in claim["text"]:
        replacement = f"{float(chart_value):g}%"
    elif "percent" in claim["text"].casefold():
        replacement = f"{_number_to_words(chart_value)} percent"
    elif "$" in claim["text"]:
        replacement = f"${float(chart_value):g}"
    elif re.search(r"\b(?:dollars?|USD)\b", claim["text"], re.IGNORECASE):
        replacement = f"{_number_to_words(chart_value)} dollars"
    else:
        replacement = _number_to_words(chart_value)
    return narration[:claim["start"]] + replacement + narration[claim["end"]:]


def _narration_chart_percentage_error(script_text, shot):
    chart_data = shot.get("chart_data")
    chart_data = chart_data if isinstance(chart_data, dict) else {}
    unit = str(chart_data.get("unit", shot.get("unit", ""))).casefold()
    if "%" not in unit and "percent" not in unit:
        return None

    labels = chart_data.get("labels")
    values = chart_data.get("values")
    if not isinstance(labels, list) or not isinstance(values, list):
        points = shot.get("data", [])
        if not isinstance(points, list):
            return None
        labels = [point.get("label") for point in points if isinstance(point, dict)]
        values = [point.get("value") for point in points if isinstance(point, dict)]
    if len(labels) != len(values):
        return None

    for claim in _extract_percentage_claims(script_text):
        context = _chart_claim_context(script_text, claim)
        if not context:
            continue
        for label, value in zip(labels, values):
            if (
                not isinstance(label, str)
                or not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not _chart_label_matches_text(label, context)
            ):
                continue
            if not math.isclose(claim["value"], float(value), rel_tol=1e-6, abs_tol=0.01):
                return (
                    f"{shot.get('shot_id', '<unknown>')}: narration says "
                    f"{claim['text']} for '{label}', but the chart shows "
                    f"{format_chart_value(value, unit)}."
                )
    return None


def _chart_render_metadata(shot, package_context=None):
    return _chart_render_metadata_for_package(shot, package_context)


def _chart_display_title(shot, chart_data):
    candidates = (
        shot.get("title"),
        shot.get("topic"),
        chart_data.get("title_question"),
        shot.get("information_beat"),
        shot.get("visual_metaphor"),
        shot.get("description"),
        shot.get("graphic_description"),
    )
    prefixes = re.compile(
        r"^(?:(?:a|the)\s+)?"
        r"(?:(?:bar|pie|line|area)\s+chart|"
        r"(?:flow|process)\s+diagram|source\s+card)"
        r"\s+(?:showing|of|for)\s+",
        re.IGNORECASE,
    )
    for candidate in candidates:
        title = _clean_visual_text(candidate)
        if not title:
            continue
        title = _clean_visual_text(prefixes.sub("", title))
        if title and not _is_generic_visual_label(title):
            return title
    return "DOCUMENTARY OVERVIEW"


def _chart_render_metadata_for_package(shot, package_context=None):
    chart_data = shot.get("chart_data")
    chart_data = chart_data if isinstance(chart_data, dict) else {}
    related = _related_truth_ledger_entries(shot, package_context)
    evidence = related[0] if related else None
    texts = _visual_context_texts(shot, package_context)
    unit = _clean_visual_text(chart_data.get("unit") or shot.get("unit"))
    if not unit:
        units = {
            fact.get("unit")
            for fact in _metric_facts_for_shot(shot, package_context)
            if fact.get("unit")
        }
        if len(units) == 1:
            unit = next(iter(units))
    denominator = _clean_visual_text(
        chart_data.get("denominator") or shot.get("denominator")
    )
    if not denominator:
        text = " ".join(texts).casefold()
        if "less than" in text and "federal revenue" in text:
            denominator = "Share of total federal revenue"
        elif "per individual" in text:
            denominator = "Per individual"
    date_range = _clean_visual_text(
        (evidence or {}).get("date")
        or chart_data.get("date_range")
        or shot.get("date_range")
    )
    if not date_range:
        dates = _extract_date_labels(texts)
        date_range = dates[0] if len(dates) == 1 else (
            f"{dates[0]}-{dates[-1]}" if dates else ""
        )
    metadata = {
        "source": _clean_visual_text(
            (evidence or {}).get("source")
            or chart_data.get("source")
            or shot.get("chart_source")
        ),
        "denominator": denominator,
        "date_range": date_range,
        "title_question": _chart_display_title(shot, chart_data),
        "unit": unit,
    }
    return metadata


def _incomplete_chart_warning(shot):
    shot_id = _clean_visual_text(shot.get("shot_id")) or "chart"
    print(_ascii_safe_log(
        f"   [08b-WARN] INCOMPLETE DATA: {shot_id} has no complete "
        "comparable series; showing documented figures where available."
    ))
    img = make_background()
    draw = ImageDraw.Draw(img)
    metadata = _chart_render_metadata_for_package(shot)
    metadata_bottom = _draw_chart_metadata(draw, metadata)
    metrics = _metric_facts_for_shot(shot)
    if metrics:
        displayed_metrics = metrics[:4]
        card_count = len(displayed_metrics)
        card_left = 300
        card_width = (W - 2 * card_left) // card_count
        card_top = max(700, metadata_bottom + 90)
        card_height = 650
        for index, metric in enumerate(displayed_metrics):
            left = card_left + index * card_width + 18
            right = card_left + (index + 1) * card_width - 18
            draw.rounded_rectangle(
                (left, card_top, right, card_top + card_height),
                radius=28,
                fill=(22, 22, 32),
                outline=GOLD if index == card_count - 1 else GOLD_DARK,
                width=5,
            )
            _draw_fitted_text(
                draw,
                metric.get("display") or _format_metric_value(
                    metric.get("value", 0), metric.get("unit", "")
                ),
                (left + right) // 2,
                card_top + 70,
                right - left - 48,
                180,
                preferred_size=132,
                min_size=38,
                bold=True,
                serif=True,
                fill=GOLD if index == card_count - 1 else WHITE,
            )
            _draw_fitted_text(
                draw,
                _clean_visual_text(metric.get("label")).upper(),
                (left + right) // 2,
                card_top + 300,
                right - left - 52,
                190,
                preferred_size=54,
                min_size=22,
                bold=True,
                fill=WHITE,
            )
            fact_source = _clean_visual_text(metric.get("source"))
            if fact_source and fact_source.casefold() != metadata.get(
                "source", ""
            ).casefold():
                _draw_fitted_text(
                    draw,
                    fact_source,
                    (left + right) // 2,
                    card_top + 530,
                    right - left - 52,
                    80,
                    preferred_size=28,
                    min_size=18,
                    bold=False,
                    fill=GREY,
                )
        return img


    labels = _derive_visual_labels(
        shot,
        4,
        ("CONTEXT", "KEY DRIVER", "IMPACT", "OUTCOME"),
    )
    chart_left = 360
    chart_width = W - 720
    chart_bottom = H - 410
    slot_width = chart_width / len(labels)
    bar_width = min(300, int(slot_width * 0.42))
    heights = (360, 520, 430, 620)
    for index, label in enumerate(labels):
        center_x = int(chart_left + slot_width * (index + 0.5))
        height = heights[index % len(heights)]
        bar_top = chart_bottom - height
        fill = GOLD if index == len(labels) - 1 else (142, 145, 154)
        draw.rounded_rectangle(
            (
                center_x - bar_width // 2,
                bar_top,
                center_x + bar_width // 2,
                chart_bottom,
            ),
            radius=18,
            fill=fill,
        )
        _draw_fitted_text(
            draw,
            label.upper(),
            center_x,
            chart_bottom + 28,
            int(slot_width - 36),
            130,
            preferred_size=46,
            min_size=20,
            bold=True,
            fill=WHITE,
        )
    _draw_fitted_text(
        draw,
        "ILLUSTRATIVE RELATIONSHIP - NOT TO SCALE",
        W // 2,
        H - 150,
        W - 600,
        70,
        preferred_size=36,
        min_size=24,
        bold=True,
        fill=GREY,
    )
    return img


def _warn_incomplete_chart_metadata(shot, metadata, unit):
    missing = []
    if not _clean_visual_text(metadata.get("source")):
        missing.append("source attribution")
    if not _clean_visual_text(metadata.get("date_range")):
        missing.append("date range")
    if (
        _clean_visual_text(unit).casefold() in {"%", "percent", "percentage"}
        and not _clean_visual_text(metadata.get("denominator"))
    ):
        missing.append("percentage denominator")
    if missing:
        shot_id = _clean_visual_text(shot.get("shot_id")) or "chart"
        print(_ascii_safe_log(
            f"   [08b-WARN] INCOMPLETE DATA METADATA: {shot_id} has no "
            f"{', '.join(missing)}; rendering supplied chart values."
        ))


def _draw_chart_metadata(draw, metadata):
    title = _clean_visual_text(metadata.get("title_question"))
    title_bottom = draw_title_banner(
        draw,
        title or "DOCUMENTARY OVERVIEW",
    )
    denominator = _clean_visual_text(metadata.get("denominator"))
    date_range = _clean_visual_text(metadata.get("date_range"))
    subtitle_parts = []
    if denominator:
        subtitle_parts.append(denominator.replace("/", " / "))
    if date_range:
        subtitle_parts.append(date_range)
    next_y = title_bottom
    if subtitle_parts:
        next_y = _draw_fitted_text(
            draw,
            " | ".join(subtitle_parts),
            W // 2,
            title_bottom + 16,
            W - 700,
            120,
            preferred_size=46,
            min_size=22,
            bold=False,
            serif=True,
            fill=WHITE,
        ) + 16

    source = _clean_visual_text(metadata.get("source"))
    if source:
        _draw_fitted_text(
            draw,
            f"Source: {source}",
            W // 2,
            H - 150,
            W - 700,
            90,
            preferred_size=38,
            min_size=20,
            bold=False,
            fill=GREY,
        )
    return next_y


def gen_bar_chart(shot):
    metadata = _chart_render_metadata(shot)
    series = _chart_series(shot, globals().get("package"))
    if not _valid_chart_series(series):
        return _incomplete_chart_warning(shot)
    values = [(_clean_visual_text(label), value) for label, value in series]
    if len({float(value) for _, value in values}) == 1:
        return _incomplete_chart_warning(shot)
    if any(value < 0 or (value == 0 and not re.search(r"\bzero\b", label, re.IGNORECASE))
           for label, value in values):
        return _incomplete_chart_warning(shot)

    unit = _clean_visual_text(
        metadata.get("unit")
        or (
            shot.get("chart_data", {}).get("unit")
            if isinstance(shot.get("chart_data"), dict)
            else ""
        )
        or shot.get("unit")
    )
    max_value = max(value for _, value in values)
    if max_value <= 0:
        return _incomplete_chart_warning(shot)

    _warn_incomplete_chart_metadata(shot, metadata, unit)
    img = make_background()
    draw = ImageDraw.Draw(img)
    metadata_bottom = _draw_chart_metadata(draw, metadata)

    cx = 360
    cw = W - 720
    chart_base = H - 400
    cy = max(650, metadata_bottom + 80)
    ch = max(1, chart_base - cy)
    draw.line([(cx, chart_base), (cx + cw, chart_base)], fill=GREY, width=4)
    bars = [
        (
            _clean_visual_text(label).upper(),
            value / max_value,
            WHITE if index < len(values) - 1 else GOLD,
        )
        for index, (label, value) in enumerate(values)
    ]
    slot_width = cw / len(bars)
    bar_width = max(80, min(300, int(slot_width * 0.52)))

    for i, (label, value, color) in enumerate(bars):
        center_x = int(cx + slot_width * (i + 0.5))
        x = center_x - bar_width // 2
        bar_h = max(20, int(value * ch * 0.72))

        # Gradient bar
        for yy in range(bar_h):
            t = yy / bar_h
            shade = int(255 * (1 - t * 0.4))
            c = (color[0]*shade//255, color[1]*shade//255, color[2]*shade//255)
            draw.rectangle(
                [
                    x,
                    chart_base - bar_h + yy,
                    x + bar_width,
                    chart_base - bar_h + yy + 1,
                ],
                fill=c,
            )

        # Highlight top
        draw.rectangle(
            [x, chart_base - bar_h, x + bar_width, chart_base - bar_h + 4],
            fill=color,
        )

        value_text = format_chart_value(values[i][1], unit)
        _draw_fitted_text(
            draw,
            value_text,
            center_x,
            max(cy, chart_base - bar_h - 112),
            int(slot_width - 26),
            100,
            preferred_size=68,
            min_size=26,
            bold=True,
            serif=True,
            fill=color,
        )
        _draw_fitted_text(
            draw,
            label,
            center_x,
            chart_base + 30,
            int(slot_width - 28),
            150,
            preferred_size=44,
            min_size=20,
            bold=True,
            fill=WHITE,
        )

    return img


def gen_source_card(shot):
    fields = _source_card_fields(shot)
    if not fields["claim"] and not fields["source"]:
        return _incomplete_chart_warning(shot)
    img = make_background()
    draw = ImageDraw.Draw(img)
    draw_title_banner(draw, "SOURCE & EVIDENCE")
    draw.line([(260, 520), (W-260, 520)], fill=GOLD, width=6)
    rows = [
        ("Source", fields["source"], GOLD_LIGHT),
        ("Data date", fields["date"], WHITE),
        ("Evidence tier", fields["source_tier"], GREY),
    ]
    rows = [row for row in rows if row[1]]
    if fields["claim"]:
        _draw_fitted_text(
            draw,
            fields["claim"],
            W // 2,
            640,
            W - 640,
            560,
            preferred_size=72,
            min_size=28,
            bold=False,
            fill=WHITE,
        )
    row_start = 1350 if fields["claim"] else 760
    row_gap = 170
    for index, (label, value, color) in enumerate(rows):
        _draw_fitted_text(
            draw,
            f"{label}: {value}",
            W // 2,
            row_start + index * row_gap,
            W - 640,
            125,
            preferred_size=50,
            min_size=24,
            bold=label == "Source",
            fill=color,
        )
    return img

# ============================================================
# GEN: FLOW DIAGRAM (DYNAMIC ENTITIES)
# ============================================================
def gen_flow_diagram(shot):
    img = make_background()
    draw = ImageDraw.Draw(img)

    title = _shot_display_title(shot, "THE PROCESS")
    draw_title_banner(draw, title)

    nodes = _extract_flow_steps(shot, 4)
    if len(nodes) < 2:
        nodes = _derive_visual_labels(
            shot,
            3,
            ("CONTEXT", "KEY FACTOR", "OUTCOME"),
        )
    n = len(nodes)

    if n == 4:
        coords = [(420, 930), (1500, 760), (2460, 760), (3420, 930)]
    elif n == 3:
        coords = [(650, 900), (W//2 - 210, 700), (W-1070, 900)]
    else:
        coords = [(700, 900), (W-1120, 900)]

    node_w, node_h = 420, 200

    # Connections
    for i in range(len(coords) - 1):
        x1 = coords[i][0] + node_w//2
        y1 = coords[i][1] + node_h//2
        x2 = coords[i+1][0] + node_w//2
        y2 = coords[i+1][1] + node_h//2

        # Gradient line
        steps = 20
        for s in range(steps):
            t = s / steps
            px = int(x1 + (x2-x1) * t)
            py = int(y1 + (y2-y1) * t)
            alpha = int(255 * (1 - abs(t - 0.5) * 1.5))
            c = (GOLD_LIGHT[0]*alpha//255, GOLD_LIGHT[1]*alpha//255, GOLD_LIGHT[2]*alpha//255)
            draw.ellipse([px-12, py-12, px+12, py+12], fill=c)

        # Arrow head
        angle = math.atan2(y2-y1, x2-x1)
        ah = 55
        draw.polygon([
            (x2, y2),
            (x2 - ah*math.cos(angle-0.4), y2 - ah*math.sin(angle-0.4)),
            (x2 - ah*math.cos(angle+0.4), y2 - ah*math.sin(angle+0.4)),
        ], fill=GOLD_LIGHT)

    # Nodes
    for (label, (nx, ny)) in zip(nodes, coords):
        # Glow behind node
        for r in range(300, 100, -20):
            a = int(40 * (1 - r/300))
            draw.ellipse([nx+node_w//2-r, ny+node_h//2-r,
                         nx+node_w//2+r, ny+node_h//2+r],
                        outline=(GOLD[0]*a//255, GOLD[1]*a//255, GOLD[2]*a//255))

        draw.rectangle([nx, ny, nx+node_w, ny+node_h],
                       fill=(22, 22, 32), outline=GOLD, width=5)

        metric = next(
            (
                fact for fact in _metric_facts_for_shot(shot)
                if fact.get("label")
                and (
                    _chart_label_matches_text(label, fact["label"])
                    or _chart_label_matches_text(fact["label"], label)
                )
            ),
            None,
        )
        _draw_fitted_text(
            draw,
            label.upper(),
            nx + node_w // 2,
            ny + 36,
            node_w - 40,
            100 if metric else node_h - 60,
            preferred_size=54,
            min_size=22,
            bold=True,
            fill=GOLD_LIGHT,
        )
        if metric:
            _draw_fitted_text(
                draw,
                metric.get("display") or _format_metric_value(
                    metric.get("value", 0), metric.get("unit", "")
                ),
                nx + node_w // 2,
                ny + 130,
                node_w - 48,
                54,
                preferred_size=36,
                min_size=20,
                bold=True,
                fill=WHITE,
            )

    metadata = _chart_render_metadata(shot)
    footer_parts = []
    if metadata.get("source"):
        footer_parts.append(f"Source: {metadata['source']}")
    if metadata.get("date_range"):
        footer_parts.append(f"Data date: {metadata['date_range']}")
    if footer_parts:
        _draw_fitted_text(
            draw,
            " | ".join(footer_parts),
            W // 2,
            H - 250,
            W - 600,
            70,
            preferred_size=30,
            min_size=18,
            bold=False,
            fill=GREY,
        )
    _draw_fitted_text(
        draw,
        "ILLUSTRATIVE PROCESS - NOT TO SCALE",
        W // 2,
        H - 150,
        W - 600,
        80,
        preferred_size=42,
        min_size=24,
        bold=False,
        serif=True,
        fill=WHITE,
    )

    return img

# ============================================================
# GEN: COMPARISON (DYNAMIC PERCENTAGES)
# ============================================================
def gen_comparison(shot):
    metadata = _chart_render_metadata(shot)
    series = _chart_series(shot, globals().get("package"))
    if not _valid_chart_series(series):
        return _incomplete_chart_warning(shot)
    values = [(_clean_visual_text(label), value) for label, value in series]
    if len({float(value) for _, value in values}) == 1 or (
        len(values) > 1 and float(values[0][1]) == float(values[1][1])
    ):
        return _incomplete_chart_warning(shot)
    if any(value < 0 or (value == 0 and not re.search(r"\bzero\b", label, re.IGNORECASE))
           for label, value in values):
        return _incomplete_chart_warning(shot)
    unit = _clean_visual_text(
        metadata.get("unit")
        or (
            shot.get("chart_data", {}).get("unit")
            if isinstance(shot.get("chart_data"), dict)
            else ""
        )
        or shot.get("unit")
    )

    img = make_background()
    draw = ImageDraw.Draw(img)
    metadata_bottom = _draw_chart_metadata(draw, metadata)

    label_y = max(640, metadata_bottom + 70)
    draw.line([(W//2, label_y - 120), (W//2, H-350)], fill=GOLD_DARK, width=6)

    for index, (label, value) in enumerate(values[:2]):
        center_x = W // 4 if index == 0 else 3 * W // 4
        color = WHITE if index == 0 else GOLD
        _draw_fitted_text(
            draw,
            _clean_visual_text(label).upper(),
            center_x,
            label_y,
            W // 2 - 260,
            220,
            preferred_size=120,
            min_size=32,
            bold=True,
            serif=True,
            fill=color,
        )
        _draw_fitted_text(
            draw,
            format_chart_value(value, unit),
            center_x,
            label_y + 270,
            W // 2 - 280,
            300,
            preferred_size=250,
            min_size=48,
            bold=True,
            serif=True,
            fill=color,
        )

    return img

# ============================================================
# GEN: EQUATION
# ============================================================
def gen_equation(shot):
    img = make_background()
    img = add_radial_glow(img, W//2, H//2, 1200, GOLD, 60)
    draw = ImageDraw.Draw(img)

    draw_title_banner(draw, _shot_display_title(shot, "THE RELATIONSHIP"))
    labels = _derive_visual_labels(
        shot,
        3,
        ("CONTEXT", "KEY FACTOR", "OUTCOME"),
    )
    centers = (W // 6, W // 2, 5 * W // 6)
    for index, (center_x, label) in enumerate(zip(centers, labels)):
        draw.rounded_rectangle(
            (center_x - 470, 840, center_x + 470, 1220),
            radius=32,
            fill=(22, 22, 32),
            outline=GOLD if index == 2 else GOLD_DARK,
            width=6,
        )
        _draw_fitted_text(
            draw,
            label.upper(),
            center_x,
            900,
            840,
            240,
            preferred_size=96,
            min_size=28,
            bold=True,
            serif=True,
            fill=GOLD_LIGHT if index == 2 else WHITE,
        )
        if index < 2:
            operator_x = (center_x + centers[index + 1]) // 2
            operator = "+" if index == 0 else "="
            _draw_fitted_text(
                draw,
                operator,
                operator_x,
                925,
                180,
                180,
                preferred_size=120,
                min_size=48,
                bold=True,
                fill=GOLD,
            )
    _draw_fitted_text(
        draw,
        "ILLUSTRATIVE RELATIONSHIP",
        W // 2,
        1390,
        W - 600,
        120,
        preferred_size=48,
        min_size=28,
        bold=False,
        serif=True,
        fill=WHITE,
    )

    return img

# ============================================================
# GEN: CONCEPT (SUBTYPE-AWARE)
# ============================================================
def gen_concept(shot):
    """Detect subtype and draw DISTINCT visual."""
    data = parse_desc(shot)
    dl = data["raw"].lower()

    img = make_background()
    img = add_radial_glow(img, W//2, H//2, 1300, GOLD, 50)
    draw = ImageDraw.Draw(img)

    if data["title"] != "CONCEPT":
        draw_title_banner(draw, data["title"])

    # Subtype detection
    is_spiral = any(k in dl for k in ["spiral", "coil", "wrap", "encircle", "loop"])
    is_chart = any(k in dl for k in ["chart", "rising", "stock", "graph", "line"])
    is_hand = any(k in dl for k in ["hand", "pull", "reach", "extract", "grab"])
    is_leverage = any(k in dl for k in ["leverage", "lift", "force", "lever", "small"])
    is_vault = any(k in dl for k in ["vault", "bank", "safe"])

    if is_spiral:
        _draw_spiral(draw, data)
    elif is_chart or is_hand:
        _draw_chart_pull(draw, data)
    elif is_vault:
        _draw_vault(draw, data)
    elif is_leverage:
        _draw_leverage(draw, data)
    else:
        _draw_generic(draw)

    draw_subtitle(draw, data["raw"])
    return img


def _draw_spiral(draw, data):
    """Debt spiral wrapping a golden tower."""
    cx, cy = W//2, H//2 + 100

    # Golden tower
    tw_w, tw_h = 220, 900
    tower_x = cx - tw_w//2
    tower_y = cy - tw_h//2

    # Tower gradient
    for y in range(tw_h):
        t = y / tw_h
        shade = int(180 + 75 * (1 - t))
        draw.rectangle([tower_x, tower_y + y, tower_x + tw_w, tower_y + y + 1],
                       fill=(GOLD[0]*shade//255, GOLD[1]*shade//255, GOLD[2]*shade//255))

    # Tower glow
    for r in range(400, 200, -30):
        a = int(50 * (1 - r/400))
        draw.ellipse([cx-r, cy-r//2, cx+r, cy+r//2],
                     outline=(GOLD[0]*a//255, GOLD[1]*a//255, GOLD[2]*a//255), width=3)

    # Red spiral (using arcs)
    for i in range(180):
        t = i / 180
        angle = t * 4 * math.pi  # 2 full turns
        radius = 380 - t * 100
        x = cx + radius * math.cos(angle)
        y = cy + (radius // 3) * math.sin(angle)
        r = 14 - int(t * 6)
        alpha = int(255 * (1 - t * 0.3))
        draw.ellipse([x-r, y-r, x+r, y+r],
                     fill=(RED[0]*alpha//255, RED[1]*alpha//255, RED[2]*alpha//255))

    _draw_fitted_text(
        draw,
        _clean_visual_text(data.get("title")) or "PROCESS",
        cx,
        cy + 500,
        W - 500,
        180,
        preferred_size=82,
        min_size=26,
        bold=True,
        serif=True,
        fill=RED,
    )


def _draw_chart_pull(draw, data):
    """Rising chart with cash being pulled out."""
    # Chart area
    x0, y0 = 400, H//2 - 400
    x1, y1 = W - 400, H//2 + 400

    # Grid
    for i in range(1, 5):
        y = y0 + (y1 - y0) * i // 5
        draw.line([(x0, y), (x1, y)], fill=GREY_DARK, width=2)

    # Axes
    draw.line([(x0, y1), (x1, y1)], fill=GREY, width=4)
    draw.line([(x0, y0), (x0, y1)], fill=GREY, width=4)

    # Rising chart line
    points = []
    n = 30
    for i in range(n):
        t = i / (n - 1)
        value = t ** 1.8
        x = x0 + t * (x1 - x0)
        y = y1 - value * (y1 - y0)
        points.append((int(x), int(y)))

    # Glowing chart line
    for width, alpha in [(20, 40), (10, 100), (5, 255)]:
        color = (GOLD[0]*alpha//255, GOLD[1]*alpha//255, GOLD[2]*alpha//255)
        for i in range(len(points) - 1):
            draw.line([points[i], points[i+1]], fill=color, width=width)

    # End point glow
    ex, ey = points[-1]
    for r in range(80, 10, -10):
        a = int(150 * (1 - r/80))
        draw.ellipse([ex-r, ey-r, ex+r, ey+r],
                     outline=(GOLD_LIGHT[0]*a//255, GOLD_LIGHT[1]*a//255, GOLD_LIGHT[2]*a//255), width=2)

    # Cash extraction — arrow from point
    px, py = ex, ey
    ax, ay = px + 250, py - 250
    draw.line([(px, py), (ax, ay)], fill=GREEN, width=8)
    draw.polygon([(ax, ay), (ax-40, ay+10), (ax-10, ay+40)], fill=GREEN)

    # Dollar sign near arrow
    amt = data["money"][0] if data["money"] else "KEY OUTCOME"
    _draw_fitted_text(
        draw,
        amt,
        ax + 540,
        ay - 90,
        1000,
        180,
        preferred_size=96,
        min_size=26,
        bold=True,
        serif=True,
        fill=GREEN,
    )


def _draw_vault(draw, data):
    """Bank vault with loan agreement."""
    cx, cy = W//2, H//2 + 100

    # Vault door — concentric circles
    for r in range(450, 100, -30):
        shade = 60 + (450 - r) * 40 // 350
        draw.ellipse([cx-r, cy-r, cx+r, cy+r],
                     outline=(shade, shade, shade+20), width=15)

    # Handle
    handle_r = 180
    draw.ellipse([cx-handle_r, cy-handle_r, cx+handle_r, cy+handle_r],
                 outline=GOLD_DARK, width=10)
    for angle in range(0, 360, 45):
        rad = math.radians(angle)
        x = cx + 130 * math.cos(rad)
        y = cy + 130 * math.sin(rad)
        draw.ellipse([x-25, y-25, x+25, y+25], fill=GOLD)

    # Center opening glow
    for r in range(80, 10, -10):
        a = int(200 * (1 - r/80))
        draw.ellipse([cx-r, cy-r, cx+r, cy+r],
                     fill=(GOLD_LIGHT[0]*a//255, GOLD_LIGHT[1]*a//255, GOLD_LIGHT[2]*a//255))

    # A document emerging from the vault
    doc_x = cx + 300
    doc_y = cy - 200
    doc_w, doc_h = 400, 400
    draw.rectangle([doc_x, doc_y, doc_x+doc_w, doc_y+doc_h],
                   fill=(240, 235, 220), outline=GOLD_DARK, width=3)

    _draw_fitted_text(
        draw,
        _clean_visual_text(data.get("title")) or "OFFICIAL RECORD",
        doc_x + doc_w // 2,
        doc_y + 25,
        doc_w - 50,
        85,
        preferred_size=36,
        min_size=14,
        bold=True,
        fill=(30, 30, 30),
    )

    # Fake lines
    for i in range(6):
        y = doc_y + 130 + i * 40
        draw.line([(doc_x + 30, y), (doc_x + doc_w - 30, y)], fill=(80, 80, 80), width=2)

    # Highlighted amount
    if data["money"]:
        amount = data["money"][0]
    else:
        amount = "$0"

    _draw_fitted_text(
        draw,
        amount,
        doc_x + doc_w // 2,
        doc_y + 285,
        doc_w - 50,
        95,
        preferred_size=78,
        min_size=20,
        bold=True,
        serif=True,
        fill=RED,
    )


def _draw_leverage(draw, data):
    """Small force lifting big block."""
    # Small circle (force)
    fx, fy = 600, H//2 + 100
    draw.ellipse([fx-100, fy-100, fx+100, fy+100], fill=GOLD)

    # Force label
    f_lbl = load_font(56, bold=True)
    bbox = draw.textbbox((0, 0), "LEVERAGE", font=f_lbl)
    draw.text((fx - (bbox[2]-bbox[0])//2, fy + 130), "LEVERAGE", font=f_lbl, fill=WHITE)

    # Arrow
    draw.line([(fx+120, fy), (1400, fy)], fill=GOLD_LIGHT, width=10)
    draw.polygon([(1400, fy), (1360, fy-40), (1360, fy+40)], fill=GOLD_LIGHT)

    # Big block
    draw.rectangle([1500, H//2-400, 3100, H//2+400],
                   fill=(25, 25, 35), outline=GOLD, width=6)

    # Block content
    block_txt = data["money"][0] if data["money"] else "SUBJECT"
    _draw_fitted_text(
        draw,
        block_txt,
        2300,
        H // 2 - 90,
        1450,
        300,
        preferred_size=115,
        min_size=30,
        bold=True,
        serif=True,
        fill=GOLD,
    )

    note = "Small force. Massive control."
    note_font = load_font(60, serif=True)
    bbox = draw.textbbox((0, 0), note, font=note_font)
    draw.text(((W-(bbox[2]-bbox[0]))//2, H-240),
              note, font=note_font, fill=WHITE)


def _draw_generic(draw):
    """Draw a topic-neutral abstract concept visual."""
    cx, cy = W//2, H//2 + 50

    # Concentric focus rings
    for r in range(600, 100, -50):
        t = (600 - r) / 500
        shade = int(100 + 155 * t)
        draw.ellipse([cx-r, cy-r, cx+r, cy+r],
                     outline=(GOLD[0]*shade//255, GOLD[1]*shade//255, GOLD[2]*shade//255),
                     width=4)

    draw.ellipse(
        [cx - 110, cy - 110, cx + 110, cy + 110],
        fill=(24, 24, 34),
        outline=GOLD_LIGHT,
        width=8,
    )
    draw.ellipse(
        [cx - 34, cy - 34, cx + 34, cy + 34],
        fill=GOLD,
    )


_STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}
_STATE_TILE_LAYOUT = (
    ("WA", "ID", "MT", "ND", "MN", "WI", "MI", None, "NY", "VT", "NH", "ME"),
    ("OR", "NV", "WY", "SD", "IA", "IL", "IN", "OH", "PA", "NJ", "MA", "RI"),
    ("CA", "UT", "CO", "NE", "MO", "KY", "WV", "VA", "MD", "DE", "CT", None),
    (None, "AZ", "NM", "KS", "AR", "TN", "NC", "SC", None, None, None, None),
    (None, None, "OK", "LA", "MS", "AL", "GA", None, None, None, None, None),
    ("AK", "HI", "TX", None, None, None, None, "FL", None, None, None, None),
)


def _visual_source_text(shot):
    return " ".join(
        str(shot.get(key, "")).strip()
        for key in (
            "mechanism", "metaphor", "visual_metaphor", "information_beat",
            "graphic_description", "visual_adds",
        )
        if shot.get(key) is not None and str(shot.get(key)).strip()
    )


def _has_mechanism_or_metaphor(shot):
    return any(
        isinstance(shot.get(key), str)
        and shot[key].strip().casefold() not in {"", "none", "n/a", "na"}
        for key in ("mechanism", "metaphor", "visual_metaphor")
    )


def _find_us_state(shot, visual_text=None):
    reverse_names = {abbr: name.title() for name, abbr in _STATE_NAMES.items()}
    for key in ("jurisdiction", "state"):
        value = str(shot.get(key, "")).strip()
        if not value:
            continue
        normalized = value.casefold()
        if normalized in _STATE_NAMES:
            abbr = _STATE_NAMES[normalized]
            return abbr, reverse_names[abbr]
        if normalized.upper() in reverse_names:
            abbr = normalized.upper()
            return abbr, reverse_names[abbr]

    text = (visual_text or _visual_source_text(shot)).casefold()
    for state_name in sorted(_STATE_NAMES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(state_name)}\b", text):
            abbr = _STATE_NAMES[state_name]
            return abbr, reverse_names[abbr]
    return None, None


def _classify_concept_visual(shot):
    """Select a diagram from the shot's stated mechanism or metaphor."""
    if not _has_mechanism_or_metaphor(shot):
        return "title_card"

    text = _visual_source_text(shot).casefold()
    state_abbr, _state_name = _find_us_state(shot, text)
    jurisdiction_words = (
        "jurisdiction", "state law", "asset protection", "domicile",
        "tax haven", "trust law", "state protection",
    )
    if state_abbr and any(word in text for word in jurisdiction_words):
        return "jurisdiction_map"

    if "foundation" in text:
        return "foundation_distribution"
    if re.search(r"\b(grat|annuity|beneficiar(?:y|ies))\b", text):
        return "trust_flow"
    if any(
        term in text
        for term in (
            "tax loophole", "loophole", "buy borrow die", "buy-borrow-die",
            "tax avoidance", "estate tax strategy", "step-up basis", "step up basis",
        )
    ):
        return "tax_loophole"
    if re.search(r"\btrust\b", text):
        return "trust_flow"
    if state_abbr:
        return "jurisdiction_map"
    return "concept"


def _visual_title(shot, default):
    for key in ("metaphor", "visual_metaphor", "mechanism", "graphic_description"):
        value = _clean_visual_text(shot.get(key))
        if value:
            return value
    return _clean_visual_text(default)


def gen_title_card(shot):
    """Render the explicit no-mechanism fallback as a legible animated title card."""
    data = parse_desc(shot)
    title = _visual_title(
        shot,
        str(shot.get("information_beat") or shot.get("title") or ""),
    )
    title = title or _clean_visual_text(shot.get("visual_adds"))
    title = title or "DOCUMENTED FINDING"

    img = make_background()
    img = add_radial_glow(img, W // 2, H // 2, 1300, GOLD, 38)
    draw = ImageDraw.Draw(img)
    title_bottom = _draw_fitted_text(
        draw,
        title,
        W // 2,
        430,
        W - 560,
        760,
        preferred_size=150,
        min_size=38,
        bold=True,
        serif=True,
        fill=WHITE,
    )

    key_number = _clean_visual_text(
        (data["money"] or data["percent"] or [""])[0]
    )
    if key_number:
        number_bottom = _draw_fitted_text(
            draw,
            key_number,
            W // 2,
            min(H - 500, title_bottom + 55),
            W - 700,
            250,
            preferred_size=180,
            min_size=48,
            bold=True,
            serif=True,
            fill=GOLD,
        )
        draw.line(
            [(W // 2 - 550, number_bottom + 18), (W // 2 + 550, number_bottom + 18)],
            fill=GOLD_LIGHT,
            width=7,
        )
    else:
        underline_y = min(H - 300, title_bottom + 40)
        draw.line(
            [(W // 2 - 700, underline_y), (W // 2 + 700, underline_y)],
            fill=GOLD_DARK,
            width=7,
        )
    return img


def gen_trust_flow_diagram(shot):
    img = make_background()
    img = add_radial_glow(img, W // 2, H // 2, 1400, GOLD, 28)
    draw = ImageDraw.Draw(img)
    draw_title_banner(draw, "TRUST MONEY FLOW")

    box_y = 820
    box_w, box_h = 950, 500
    box_xs = (170, 1445, 2720)
    labels = ("ASSETS\nIN", "ANNUITY\nPAYMENTS OUT", "REMAINDER TO\nBENEFICIARIES")
    label_font = load_font(76, bold=True, serif=True)
    for x, label in zip(box_xs, labels):
        draw.rounded_rectangle(
            (x, box_y, x + box_w, box_y + box_h),
            radius=28,
            fill=(18, 22, 30),
            outline=GOLD,
            width=8,
        )
        draw.multiline_text(
            (x + box_w // 2, box_y + box_h // 2),
            label,
            font=label_font,
            fill=WHITE,
            anchor="mm",
            align="center",
            spacing=12,
        )
    draw_subtitle(
        draw,
        str(shot.get("visual_adds") or "Shows how assets, payments, and remainder move."),
        y=H - 250,
    )
    arrow_y = (box_y + box_h // 2) / 2
    segments = (
        ((box_xs[0] + box_w) / 2, arrow_y, box_xs[1] / 2, arrow_y),
        ((box_xs[1] + box_w) / 2, arrow_y, box_xs[2] / 2, arrow_y),
    )
    return img, {"segments": segments}


def gen_foundation_distribution(shot):
    img = make_background()
    img = add_radial_glow(img, W // 2, H // 2, 1200, GOLD, 25)
    draw = ImageDraw.Draw(img)
    draw_title_banner(draw, "FOUNDATION DISTRIBUTION")
    draw.rounded_rectangle(
        (500, 1060, W - 500, 1350),
        radius=36,
        fill=(35, 35, 45),
        outline=GOLD_DARK,
        width=6,
    )
    draw_subtitle(
        draw,
        str(shot.get("visual_adds") or "Separates annual distribution from retained growth."),
        y=H - 250,
    )
    return img


def _tax_counter_value(shot):
    for key in ("tax_without", "tax_before", "before_tax", "tax_amount"):
        value = shot.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip():
            return value.strip()
    for point in shot.get("data", []):
        if not isinstance(point, dict):
            continue
        label = str(point.get("label", "")).casefold()
        if any(word in label for word in ("without", "before", "owed")):
            value = point.get("value")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value
            if isinstance(value, str) and value.strip():
                return value.strip()
    data = parse_desc(shot)
    return data["money"][0] if data["money"] else "TAX OWED"


def gen_tax_loophole_comparison(shot):
    img = make_background()
    img = add_radial_glow(img, W // 2, H // 2, 1300, GOLD, 25)
    draw = ImageDraw.Draw(img)
    draw_title_banner(draw, "BEFORE / AFTER THE TAX STRATEGY")
    draw.line([(W // 2, 540), (W // 2, H - 420)], fill=GOLD_DARK, width=8)
    panel_font = load_font(86, bold=True, serif=True)
    left = "WITHOUT THE STRATEGY"
    right = "WITH THE STRATEGY"
    draw.multiline_text(
        (W // 4, 620), textwrap.fill(left, width=18), font=panel_font,
        fill=WHITE, anchor="ma", align="center", spacing=10,
    )
    draw.multiline_text(
        (3 * W // 4, 620), textwrap.fill(right, width=18), font=panel_font,
        fill=GOLD, anchor="ma", align="center", spacing=10,
    )
    draw.text((W // 4, 1050), "TAX OWED", font=load_font(56), fill=WHITE, anchor="mm")
    draw.text((3 * W // 4, 1050), "TAX PAID", font=load_font(56), fill=GOLD, anchor="mm")
    draw_subtitle(
        draw,
        str(shot.get("visual_adds") or "Shows the difference between the two tax outcomes."),
        y=H - 250,
    )
    return img, {
        "left_value": _tax_counter_value(shot),
        "right_value": 0,
    }


def gen_jurisdiction_map(shot, state_abbr, state_name):
    img = make_background()
    draw = ImageDraw.Draw(img)
    draw_title_banner(draw, "U.S. JURISDICTION MAP")

    tile_w, tile_h, gap_x, gap_y = 220, 160, 16, 16
    columns = len(_STATE_TILE_LAYOUT[0])
    map_width = columns * tile_w + (columns - 1) * gap_x
    origin_x = (W - map_width) // 2
    origin_y = 570
    focus = None
    state_font = load_font(58, bold=True)
    for row, state_row in enumerate(_STATE_TILE_LAYOUT):
        for column, abbreviation in enumerate(state_row):
            if not abbreviation:
                continue
            x = origin_x + column * (tile_w + gap_x)
            y = origin_y + row * (tile_h + gap_y)
            selected = abbreviation == state_abbr
            fill = GOLD if selected else (20, 25, 35)
            text_color = BLACK if selected else WHITE
            draw.rounded_rectangle(
                (x, y, x + tile_w, y + tile_h),
                radius=12,
                fill=fill,
                outline=GOLD_LIGHT if selected else GREY_DARK,
                width=6 if selected else 3,
            )
            draw.text(
                (x + tile_w // 2, y + tile_h // 2),
                abbreviation,
                font=state_font,
                fill=text_color,
                anchor="mm",
            )
            if selected:
                focus = (
                    (x + tile_w // 2) / 2,
                    (y + tile_h // 2) / 2,
                )

    state_label = f"JURISDICTION: {state_name.upper()} ({state_abbr})"
    draw.text(
        (W // 2, H - 290),
        state_label,
        font=load_font(72, bold=True, serif=True),
        fill=GOLD_LIGHT,
        anchor="mm",
    )
    draw_subtitle(
        draw,
        str(shot.get("visual_adds") or "Locates the state behind the legal strategy."),
        y=H - 200,
    )
    return img, {"focus": focus}


def _render_mechanism_visual(shot):
    diagram_type = _classify_concept_visual(shot)
    if diagram_type == "title_card":
        return gen_title_card(shot), "text", None, True
    if diagram_type == "trust_flow":
        image, animation_data = gen_trust_flow_diagram(shot)
        return image, "flow", animation_data, False
    if diagram_type == "foundation_distribution":
        return gen_foundation_distribution(shot), "foundation", None, False
    if diagram_type == "tax_loophole":
        image, animation_data = gen_tax_loophole_comparison(shot)
        return image, "counter", animation_data, False
    if diagram_type == "jurisdiction_map":
        state_abbr, state_name = _find_us_state(shot)
        image, animation_data = gen_jurisdiction_map(shot, state_abbr, state_name)
        return image, "map", animation_data, False
    return gen_concept(shot), "text", None, False


# ============================================================
# GEN: DOCUMENT (DYNAMIC CONTENT)
# ============================================================
def gen_document(shot):
    data = parse_desc(shot)
    img = make_background()
    draw = ImageDraw.Draw(img)

    # Document paper
    doc_x, doc_y = 400, 350
    doc_w, doc_h = W-800, H-700

    # Paper shadow
    draw.rectangle([doc_x+30, doc_y+30, doc_x+doc_w+30, doc_y+doc_h+30],
                   fill=(0, 0, 0))
    draw.rectangle([doc_x, doc_y, doc_x+doc_w, doc_y+doc_h],
                   fill=(240, 235, 220))

    title = _shot_display_title(shot, "OFFICIAL RECORD")
    _draw_fitted_text(
        draw,
        title,
        W // 2,
        doc_y + 55,
        doc_w - 300,
        150,
        preferred_size=100,
        min_size=28,
        bold=True,
        serif=True,
        fill=(30, 30, 30),
    )

    # Gold underline
    draw.line([(doc_x+150, doc_y+220), (doc_x+doc_w-150, doc_y+220)],
              fill=(80, 60, 20), width=3)

    # Body fake text
    for i in range(10):
        y = doc_y + 280 + i * 100
        w_len = 400 + random.randint(-100, 300)
        draw.line([(doc_x+150, y), (doc_x+150+w_len, y)],
                  fill=(90, 90, 90), width=3)

    # Highlight box (for amount)
    hi_x = doc_x + doc_w - 900
    hi_y = doc_y + doc_h - 500
    hi_w, hi_h = 700, 350

    draw.rectangle([hi_x, hi_y, hi_x+hi_w, hi_y+hi_h],
                   outline=RED, width=6)
    draw.rectangle([hi_x+4, hi_y+4, hi_x+hi_w-4, hi_y+hi_h-4],
                   outline=RED, width=2)

    # Amount inside — from description
    amount = "$0"
    if data["money"]:
        amount = data["money"][0]
    elif "zero" in data["raw"].lower():
        amount = "$0"

    _draw_fitted_text(
        draw,
        amount,
        hi_x + hi_w // 2,
        hi_y + 30,
        hi_w - 50,
        180,
        preferred_size=170,
        min_size=28,
        bold=True,
        serif=True,
        fill=RED,
    )
    label = _clean_visual_text(
        shot.get("document_label")
        or shot.get("metric_label")
        or "KEY FIGURE"
    )
    _draw_fitted_text(
        draw,
        label,
        hi_x + hi_w // 2,
        hi_y + hi_h - 90,
        hi_w - 60,
        65,
        preferred_size=42,
        min_size=18,
        bold=True,
        fill=(50, 50, 50),
    )

    return img

# ============================================================
# GEN: LOGO
# ============================================================
def gen_logo(shot):
    img = make_background()
    img = add_radial_glow(img, W//2, H//2 - 200, 1000, GOLD, 70)
    draw = ImageDraw.Draw(img)

    cx, cy = W//2, H//2 - 200
    crown_w, crown_h = 600, 400
    base_y = cy + crown_h//2 - 50

    # Crown
    draw.rectangle([cx-crown_w//2, base_y, cx+crown_w//2, base_y+70], fill=GOLD)

    pts1 = [(cx-crown_w//2+40, base_y), (cx-crown_w//2+160, cy-crown_h//2), (cx-crown_w//2+280, base_y)]
    draw.polygon(pts1, fill=GOLD)

    pts2 = [(cx-160, base_y), (cx, cy-crown_h//2-60), (cx+160, base_y)]
    draw.polygon(pts2, fill=GOLD_LIGHT)

    pts3 = [(cx+crown_w//2-280, base_y), (cx+crown_w//2-160, cy-crown_h//2), (cx+crown_w//2-40, base_y)]
    draw.polygon(pts3, fill=GOLD)

    _draw_fitted_text(
        draw,
        _shot_display_title(shot, "DOCUMENTARY"),
        cx,
        cy + 260,
        W - 500,
        240,
        preferred_size=150,
        min_size=38,
        bold=True,
        serif=True,
        fill=GOLD,
    )
    brand = _clean_visual_text(
        shot.get("brand") or shot.get("subtitle") or "VISUAL IDENTITY"
    )
    _draw_fitted_text(
        draw,
        brand,
        cx,
        cy + 500,
        W - 700,
        150,
        preferred_size=82,
        min_size=28,
        bold=False,
        serif=True,
        fill=WHITE,
    )

    return img

# ============================================================
# GEN: SUMMARY
# ============================================================
def gen_summary(shot):
    img = make_background()
    draw = ImageDraw.Draw(img)

    draw_title_banner(draw, "KEY TAKEAWAYS")
    items = _derive_visual_labels(
        shot,
        5,
        ("CONTEXT", "KEY FACTOR", "MECHANISM", "IMPACT", "OUTCOME"),
    )
    row_height = 230
    for index, item in enumerate(items):
        y = 520 + index * row_height
        _draw_fitted_text(
            draw,
            f"{index + 1}.",
            460,
            y,
            180,
            150,
            preferred_size=82,
            min_size=36,
            bold=True,
            serif=True,
            fill=GOLD,
        )
        _draw_fitted_text(
            draw,
            item,
            W // 2 + 160,
            y,
            W - 940,
            170,
            preferred_size=68,
            min_size=26,
            bold=False,
            fill=WHITE,
        )

    return img

# ============================================================
# GEN: TIMELINE
# ============================================================
def gen_timeline(shot):
    img = make_background()
    draw = ImageDraw.Draw(img)

    draw_title_banner(draw, _shot_display_title(shot, "SEQUENCE OF EVENTS"))

    y = H // 2
    left, right = 480, W - 480
    draw.line([(left, y), (right, y)], fill=GOLD, width=8)
    steps = _derive_visual_labels(
        shot,
        4,
        ("CONTEXT", "DEVELOPMENT", "TURNING POINT", "OUTCOME"),
    )
    spacing = (right - left) / (len(steps) - 1)
    for index, label in enumerate(steps):
        x = int(left + spacing * index)
        draw.ellipse(
            [x - 35, y - 35, x + 35, y + 35],
            fill=GOLD_LIGHT,
            outline=GOLD,
            width=5,
        )
        _draw_fitted_text(
            draw,
            f"STAGE {index + 1}",
            x,
            y - 190,
            760,
            100,
            preferred_size=58,
            min_size=26,
            bold=True,
            fill=WHITE,
        )
        _draw_fitted_text(
            draw,
            label.upper(),
            x,
            y + 90,
            820,
            220,
            preferred_size=78,
            min_size=24,
            bold=True,
            serif=True,
            fill=GOLD,
        )
    _draw_fitted_text(
        draw,
        "ILLUSTRATIVE SEQUENCE",
        W // 2,
        H - 160,
        W - 600,
        80,
        preferred_size=42,
        min_size=24,
        bold=False,
        serif=True,
        fill=WHITE,
    )

    return img

# ============================================================
# MAPPER
# ============================================================
GENERATORS = {
    "source_card": gen_source_card,
    "big_number": gen_big_number,
    "chart": gen_bar_chart,
    "bar_chart": gen_bar_chart,
    "flow_diagram": gen_flow_diagram,
    "timeline": gen_timeline,
    "comparison": gen_comparison,
    "equation": gen_equation,
    "concept": gen_concept,
    "document": gen_document,
    "logo": gen_logo,
    "summary": gen_summary,
    "text": gen_concept,
}


def _ease_out(progress):
    progress = min(1.0, max(0.0, progress))
    return 1 - (1 - progress) ** 3


def _animated_graphic_frames(image, animation_type, animation_data=None):
    """Yield four seconds of centered, black-background motion graphics."""
    image = image.convert("RGB").resize((TARGET_W, TARGET_H), Image.LANCZOS)
    plot_left, plot_top = 220, 220
    plot_right, plot_bottom = TARGET_W - 220, 830
    chart_plot = (plot_left, plot_top, plot_right, plot_bottom)

    for frame_index in range(ANIMATION_FRAMES):
        progress = frame_index / max(1, FPS * 1.25)
        eased = _ease_out(progress)

        if animation_type == "chart":
            frame = image.copy()
            draw = ImageDraw.Draw(frame)
            draw.rectangle(chart_plot, fill=BLACK)
            revealed_height = int((plot_bottom - plot_top) * eased)
            reveal_y = plot_bottom - revealed_height
            if revealed_height:
                plot_reveal = image.crop(
                    (plot_left, reveal_y, plot_right, plot_bottom)
                )
                frame.paste(plot_reveal, (plot_left, reveal_y))
            if eased < 1:
                draw.line(
                    (plot_left, reveal_y, plot_right, reveal_y),
                    fill=GOLD_LIGHT,
                    width=4,
                )
            yield frame
            continue

        if animation_type == "flow":
            frame = image.copy()
            draw = ImageDraw.Draw(frame)
            segments = (animation_data or {}).get("segments", ())
            for index, (x0, y0, x1, y1) in enumerate(segments):
                segment_progress = min(1.0, max(0.0, eased * len(segments) - index))
                if segment_progress <= 0:
                    continue
                end_x = x0 + (x1 - x0) * segment_progress
                end_y = y0 + (y1 - y0) * segment_progress
                draw.line((x0, y0, end_x, end_y), fill=GOLD_LIGHT, width=9)
                if segment_progress >= 0.08:
                    angle = math.atan2(y1 - y0, x1 - x0)
                    arrow_size = 28
                    draw.polygon(
                        [
                            (end_x, end_y),
                            (
                                end_x - arrow_size * math.cos(angle - 0.55),
                                end_y - arrow_size * math.sin(angle - 0.55),
                            ),
                            (
                                end_x - arrow_size * math.cos(angle + 0.55),
                                end_y - arrow_size * math.sin(angle + 0.55),
                            ),
                        ],
                        fill=GOLD_LIGHT,
                    )
            yield frame
            continue

        if animation_type == "foundation":
            frame = image.copy()
            draw = ImageDraw.Draw(frame)
            bar_x, bar_y, bar_w, bar_h = 250, 555, 1420, 150
            distribution_progress = min(1.0, eased * 2.0)
            growth_progress = min(1.0, max(0.0, (eased - 0.25) / 0.75))
            draw.rounded_rectangle(
                (bar_x, bar_y, bar_x + bar_w, bar_y + bar_h),
                radius=24,
                fill=(35, 35, 45),
                outline=GOLD_DARK,
                width=4,
            )
            distribution_w = int(bar_w * 0.05 * distribution_progress)
            growth_w = int(bar_w * 0.95 * growth_progress)
            if distribution_w:
                draw.rectangle(
                    (bar_x, bar_y, bar_x + distribution_w, bar_y + bar_h),
                    fill=GOLD_LIGHT,
                )
            if growth_w:
                growth_x = bar_x + int(bar_w * 0.05)
                draw.rectangle(
                    (growth_x, bar_y, min(bar_x + bar_w, growth_x + growth_w), bar_y + bar_h),
                    fill=GOLD,
                )
            label_font = load_font(54, bold=True)
            if eased > 0.18:
                label_y = 435 + int(45 * (1 - eased))
                draw.text(
                    (bar_x, label_y),
                    "5% DISTRIBUTED",
                    font=label_font,
                    fill=GOLD_LIGHT,
                )
            if eased > 0.4:
                label_y = 435 + int(45 * (1 - eased))
                draw.text(
                    (bar_x + 560, label_y),
                    "95% RETAINED / GROWTH",
                    font=label_font,
                    fill=WHITE,
                )
            yield frame
            continue

        if animation_type == "counter":
            frame = image.copy()
            draw = ImageDraw.Draw(frame)
            values = animation_data or {}
            counter_font = load_font(112, bold=True, serif=True)

            def counter_text(raw_value):
                if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
                    return "$" + format(raw_value * eased, ",.0f")
                text_value = str(raw_value or "").strip()
                amount_match = re.match(
                    r"^\$?\s*([\d,]+(?:\.\d+)?)\s*([kmbt])?$",
                    text_value,
                    re.IGNORECASE,
                )
                if amount_match:
                    amount = float(amount_match.group(1).replace(",", ""))
                    suffix = (amount_match.group(2) or "").upper()
                    if suffix:
                        animated_amount = amount * eased
                        formatted = f"{animated_amount:.1f}".rstrip("0").rstrip(".")
                        return "$" + formatted + suffix
                    return "$" + format(amount * eased, ",.0f")
                visible_count = int(math.ceil(len(text_value) * eased))
                return text_value[:visible_count]

            left_text = counter_text(values.get("left_value", "TAX OWED"))
            right_text = counter_text(values.get("right_value", 0))
            for x, text_value, color in (
                (TARGET_W // 4, left_text, WHITE),
                (3 * TARGET_W // 4, right_text, GOLD),
            ):
                if text_value:
                    bbox = draw.textbbox((0, 0), text_value, font=counter_font)
                    draw.text(
                        (x - (bbox[2] - bbox[0]) // 2, 650),
                        text_value,
                        font=counter_font,
                        fill=color,
                    )
            yield frame
            continue

        if animation_type == "map":
            frame = image.copy()
            draw = ImageDraw.Draw(frame)
            focus = (animation_data or {}).get("focus")
            if focus:
                phase = (frame_index % FPS) / FPS
                radius = 24 + int(54 * phase)
                x, y = focus
                draw.ellipse(
                    (x - radius, y - radius, x + radius, y + radius),
                    outline=GOLD_LIGHT,
                    width=7,
                )
                draw.ellipse((x - 13, y - 13, x + 13, y + 13), fill=WHITE)
            yield frame
            continue

        fade = 0.92 + 0.08 * eased
        frame = Image.blend(
            Image.new("RGB", (TARGET_W, TARGET_H), BLACK),
            image,
            fade,
        )
        yield frame


def _write_animated_mp4(frames, output_path):
    """Encode streamed PNG frames to an opaque H.264 MP4."""
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-threads", os.environ.get("SWC_FFMPEG_THREADS", "0"),
        "-f", "image2pipe", "-framerate", str(FPS), "-vcodec", "png",
        "-i", "pipe:0", "-frames:v", str(ANIMATION_FRAMES),
        "-vf", "format=yuv420p",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", str(FPS), str(output_path),
    ]
    with tempfile.TemporaryFile() as error_log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=error_log,
        )
        try:
            for frame in frames:
                buffer = io.BytesIO()
                frame.save(buffer, format="PNG")
                process.stdin.write(buffer.getvalue())
            process.stdin.close()
        except Exception:
            process.kill()
            process.wait()
            raise

        try:
            return_code = process.wait(timeout=180)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        error_log.seek(0)
        error_text = error_log.read().decode("utf-8", errors="replace")
    if return_code != 0:
        raise RuntimeError(
            f"FFmpeg animated render failed ({return_code}): {error_text[-1200:]}"
        )


def _validate_mp4(path):
    """Confirm an output is a readable MP4 with a video stream and duration."""
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            print(_ascii_safe_log(f"   [08b-VALIDATION] Missing or empty MP4: {path}"))
            return False
    except OSError as exc:
        print(_ascii_safe_log(
            f"   [08b-VALIDATION] Could not inspect MP4 {path}: {exc}"
        ))
        return False
    command = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=format_name,duration:stream=codec_type,width,height",
        "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(_ascii_safe_log(
            f"   [08b-VALIDATION] ffprobe failed for {path}: {exc}"
        ))
        return False
    if result.returncode != 0:
        print(_ascii_safe_log(
            f"   [08b-VALIDATION] Invalid media {path}: {result.stderr[-300:]}"
        ))
        return False
    try:
        metadata = json.loads(result.stdout)
        if not isinstance(metadata, dict):
            raise ValueError("ffprobe returned a non-object response.")
        media_format = metadata.get("format", {})
        streams = metadata.get("streams", [])
        if not isinstance(media_format, dict) or not isinstance(streams, list):
            raise ValueError("ffprobe returned incomplete media metadata.")
        duration = float(media_format.get("duration", 0))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        print(_ascii_safe_log(
            f"   [08b-VALIDATION] Could not read media metadata for {path}: {exc}"
        ))
        return False
    video_streams = []
    for stream in streams:
        if not isinstance(stream, dict) or stream.get("codec_type") != "video":
            continue
        try:
            width = int(stream.get("width", 0))
            height = int(stream.get("height", 0))
        except (TypeError, ValueError):
            continue
        if width > 0 and height > 0:
            video_streams.append(stream)
    format_names = set(str(media_format.get("format_name", "")).split(","))
    return bool(video_streams and duration > 0 and "mp4" in format_names)


def _make_resilient_fallback_image(shot):
    """Build a clean contextual slide when a non-AI renderer raises."""
    image = make_background()
    draw = ImageDraw.Draw(image)
    draw_title_banner(draw, _shot_display_title(shot, "DOCUMENTARY OVERVIEW"))
    labels = _derive_visual_labels(
        shot,
        3,
        ("CONTEXT", "KEY FACTOR", "OUTCOME"),
    )
    centers = (W // 4, W // 2, 3 * W // 4)
    for index in range(len(centers) - 1):
        draw.line(
            (centers[index] + 440, 1050, centers[index + 1] - 440, 1050),
            fill=GOLD_DARK,
            width=8,
        )
    for index, (center_x, label) in enumerate(zip(centers, labels)):
        draw.rounded_rectangle(
            (center_x - 440, 850, center_x + 440, 1250),
            radius=28,
            fill=(22, 22, 32),
            outline=GOLD if index == 2 else GOLD_DARK,
            width=6,
        )
        _draw_fitted_text(
            draw,
            label.upper(),
            center_x,
            930,
            780,
            220,
            preferred_size=82,
            min_size=26,
            bold=True,
            fill=GOLD_LIGHT if index == 2 else WHITE,
        )
    _draw_fitted_text(
        draw,
        "ILLUSTRATIVE VISUAL",
        W // 2,
        H - 160,
        W - 600,
        80,
        preferred_size=42,
        min_size=24,
        bold=False,
        serif=True,
        fill=WHITE,
    )
    return image


def _render_graphic_mp4(image, shot_id, animation_type, animation_data=None):
    """Render a still or animated graphic and validate its encoded MP4."""
    image = add_subtle_vignette(add_film_grain(image, amount=5))
    image = image.convert("RGB").resize((TARGET_W, TARGET_H), Image.LANCZOS)
    sample = image.resize((64, 36), Image.Resampling.BOX)
    pixels = [
        sample.getpixel((x, y))
        for y in range(sample.height)
        for x in range(sample.width)
    ]
    gold_pixels = sum(
        red >= 120 and red > green > blue and 15 < red - green < 150
        and green - blue > 15
        for red, green, blue in pixels
    )
    gold_frame_percent = round(100 * gold_pixels / len(pixels), 2)

    png_path = VAULT_DIR / f"{shot_id}.png"
    image.save(png_path, "PNG", optimize=True)
    mp4_path = VAULT_DIR / f"{shot_id}.mp4"
    temporary_mp4_path = mp4_path.with_name(
        f"{mp4_path.stem}.partial.mp4"
    )
    try:
        if animation_type:
            _write_animated_mp4(
                _animated_graphic_frames(image, animation_type, animation_data),
                temporary_mp4_path,
            )
        else:
            total_frames = ANIMATION_FRAMES
            command = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-threads", os.environ.get("SWC_FFMPEG_THREADS", "0"),
                "-loop", "1", "-i", str(png_path),
                "-t", str(ANIMATION_SECONDS),
                "-vf", (
                    f"scale={TARGET_W*2}:{TARGET_H*2},"
                    f"zoompan=z='min(zoom+0.00035,1.05)':"
                    f"d={total_frames}:s={TARGET_W}x{TARGET_H}:fps={FPS},"
                    "fade=t=in:st=0:d=0.6,format=yuv420p"
                ),
                "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-r", str(FPS),
                str(temporary_mp4_path),
            ]
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError(
                    f"FFmpeg failed (exit {result.returncode}): "
                    f"{_ascii_safe_log(result.stderr[-500:])}"
                )
        if not _validate_mp4(temporary_mp4_path):
            raise RuntimeError(
                f"FFmpeg produced an invalid MP4: {temporary_mp4_path}"
            )
        temporary_mp4_path.replace(mp4_path)
    finally:
        if temporary_mp4_path.is_file():
            try:
                temporary_mp4_path.unlink()
            except OSError as cleanup_error:
                print(_ascii_safe_log(
                    f"   [08b-WARN] Could not remove partial MP4 "
                    f"{temporary_mp4_path}: {cleanup_error}"
                ))
    return mp4_path, gold_frame_percent


script_data = package.get("script", {})
narration_text = (
    script_data.get("full_text", "")
    if isinstance(script_data, dict)
    else script_data if isinstance(script_data, str) else ""
)
for chart_shot in graphic_shots:
    if chart_shot.get("graphic_type") not in {"chart", "bar_chart", "comparison"}:
        continue
    percentage_error = _narration_chart_percentage_error(narration_text, chart_shot)
    if percentage_error:
        print(_ascii_safe_log(
            f"   [08B-SYNC] Percentage mismatch detected: {percentage_error}"
        ))
        chart_data = chart_shot.get("chart_data")
        chart_data = chart_data if isinstance(chart_data, dict) else {}
        chart_labels = chart_data.get("labels", [])
        chart_values = chart_data.get("values", [])
        if not isinstance(chart_labels, list) or not isinstance(chart_values, list):
            chart_points = chart_shot.get("data", [])
            chart_points = chart_points if isinstance(chart_points, list) else []
            chart_labels = [
                point.get("label") for point in chart_points if isinstance(point, dict)
            ]
            chart_values = [
                point.get("value") for point in chart_points if isinstance(point, dict)
            ]

        mismatched_label = next(
            (
                label for label in chart_labels
                if isinstance(label, str) and f"for '{label}'" in percentage_error
            ),
            None,
        )
        target_values = [
            value for label, value in zip(chart_labels, chart_values)
            if mismatched_label is None or label == mismatched_label
        ]
        original_narration = narration_text
        for chart_value in target_values:
            if isinstance(chart_value, (int, float)) and not isinstance(chart_value, bool):
                narration_text = _force_narration_to_chart(
                    narration_text, chart_value, mismatched_label
                )

        if isinstance(script_data, dict):
            script_data["full_text"] = narration_text
        elif isinstance(script_data, str):
            package["script"] = narration_text

        shot_narration = chart_shot.get("narration")
        if isinstance(shot_narration, str) and shot_narration:
            for chart_value in target_values:
                if isinstance(chart_value, (int, float)) and not isinstance(chart_value, bool):
                    shot_narration = _force_narration_to_chart(
                        shot_narration, chart_value, mismatched_label
                    )
            chart_shot["narration"] = shot_narration
        elif narration_text != original_narration:
            narration_error = _narration_chart_percentage_error(narration_text, chart_shot)
            claim_match = re.search(r"narration says (.+?) for ", narration_error or "")
            if claim_match:
                chart_shot["narration"] = claim_match.group(1)

        percentage_error = _narration_chart_percentage_error(narration_text, chart_shot)
        if percentage_error:
            print(_ascii_safe_log(
                f"   [08B-WARN] Percentage mismatch survived repair: "
                f"{percentage_error} - rendering anyway"
            ))
        else:
            print(_ascii_safe_log(
                f"   [08B-SYNC] {chart_shot.get('shot_id', '<unknown>')}: "
                f"narration synced to chart values {target_values}"
            ))


# ============================================================
# GENERATE ALL
# ============================================================
print("=" * 74)
print(f"GENERATING {len(graphic_shots)} GRAPHICS")
print("=" * 74)
print()

success = 0
failed = 0
failed_list = []

def _render_one_graphic(shot, index):
    shot_id = shot.get("shot_id", f"graphic_{index}")
    safe_shot_id = re.sub(
        r"[^A-Za-z0-9._-]+",
        "_",
        _normalize_ascii_text(shot_id),
    ).strip("._-") or f"graphic_{index}"
    gtype = _clean_visual_text(shot.get("graphic_type")) or "concept"
    duration = shot.get("duration", 6)
    print(_ascii_safe_log(
        f"[{index}/{len(graphic_shots)}] {shot_id} ({gtype}, {duration}s)"
    ))

    has_structured_data = any(
        shot.get(field)
        for field in (
            "mechanism",
            "data",
            "chart_data",
            "metrics",
            "amount",
            "value",
            "tax_without",
            "tax_with",
        )
    )
    if gtype == "concept" and not has_structured_data:
        try:
            ai_prompt = parse_desc(shot).get("raw", "").strip()
            if not ai_prompt:
                ai_prompt = str(
                    shot.get("information_beat") or shot.get("title") or shot_id
                )
            ai_video_path = generate_cinematic_ai_video(
                ai_prompt,
                shot_id,
                VAULT_DIR,
            )
        except Exception as exc:
            ai_video_path = None
            print(_ascii_safe_log(
                f"   [CF-ERR] Unexpected AI rendering failure for {shot_id}: {exc}"
            ))
        ai_video_valid = False
        if ai_video_path:
            try:
                ai_video_valid = _validate_mp4(ai_video_path)
            except (OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
                print(_ascii_safe_log(
                    f"   [CF-ERR] Could not validate AI video for {shot_id}: {exc}"
                ))
        if ai_video_valid:
            shot["rendered_file"] = str(ai_video_path)
            shot["renderer"] = "pil"
            print(_ascii_safe_log(
                f"   [CF] Cloudflare Workers AI video: {ai_video_path}"
            ))
            return True
        shot.pop("rendered_file", None)
        shot.pop("renderer", None)
        print(_ascii_safe_log(
            f"   [CF-ERR] AI video generation failed for {shot_id}; "
            "falling back to structured graphics."
        ))

    def prepare_visual():
        animation_type = None
        animation_data = None
        if gtype in {"concept", "title_card"}:
            image, animation_type, animation_data, title_card_fallback = (
                _render_mechanism_visual(shot)
            )
            shot["visual_route"] = (
                "title_card"
                if title_card_fallback
                else _classify_concept_visual(shot)
            )
            if title_card_fallback:
                try:
                    shot["duration"] = min(
                        ANIMATION_SECONDS,
                        max(0.5, float(duration)),
                    )
                except (TypeError, ValueError):
                    shot["duration"] = float(ANIMATION_SECONDS)
        else:
            generator = GENERATORS.get(gtype, gen_concept)
            if gtype in {"chart", "bar_chart"}:
                animation_type = "chart"
            elif gtype == "comparison":
                animation_type = "comparison"
            elif gtype in {
                "big_number", "equation", "summary", "source_card", "document",
                "logo", "text",
            }:
                animation_type = "text"
            image = generator(shot)
        return image, animation_type, animation_data

    if index == 1 and not shot.get("camera_movement"):
        shot["camera_movement"] = "zoom_in"
    if index == 1 and not shot.get("motion"):
        shot["motion"] = "zoom_in"
    try:
        image, animation_type, animation_data = prepare_visual()
        mp4_path, gold_frame_percent = _render_graphic_mp4(
            image,
            safe_shot_id,
            animation_type,
            animation_data,
        )
    except Exception as exc:
        print(_ascii_safe_log(
            f"   [08b-WARN] Rendering {shot_id} failed; using a contextual "
            f"fallback: {exc}"
        ))
        try:
            fallback_image = _make_resilient_fallback_image(shot)
            mp4_path, gold_frame_percent = _render_graphic_mp4(
                fallback_image,
                safe_shot_id,
                None,
            )
            shot["visual_route"] = "resilient_fallback"
        except Exception as fallback_exc:
            print(_ascii_safe_log(
                f"   [08b-ERR] Fallback rendering failed for {shot_id}: "
                f"{fallback_exc}"
            ))
            return False

    try:
        output_size = mp4_path.stat().st_size
    except OSError as exc:
        print(_ascii_safe_log(
            f"   [08b-ERR] Could not read rendered output {mp4_path}: {exc}"
        ))
        return False
    shot["renderer"] = "pil"
    shot["font_sizes"] = shot.get(
        "font_sizes",
        {"title": 64, "subtitle": 32, "body": 20},
    )
    shot["gold_frame_percent"] = gold_frame_percent
    print(_ascii_safe_log(
        f"   [OK] {safe_shot_id}.mp4 "
        f"({output_size / 1024:.1f} KB)"
    ))
    return True


for i, shot in enumerate(graphic_shots, 1):
    if _render_one_graphic(shot, i):
        success += 1
    else:
        failed += 1
        failed_list.append(_ascii_safe_log(shot.get("shot_id", f"graphic_{i}")))

# Persist measured graphic palette coverage only for rendered shots.
package_temp = package_file.with_name(package_file.name + ".tmp")
with package_temp.open("w", encoding="utf-8", newline="\n") as stream:
    json.dump(package, stream, indent=2, ensure_ascii=False)
    stream.write("\n")
package_temp.replace(package_file)

# ============================================================
# REPORT
# ============================================================
print()
print("=" * 74)
print("GENERATION COMPLETE")
print("=" * 74)
print()
print(f"Success: {success}/{len(graphic_shots)}")
print(f"Failed:  {failed}/{len(graphic_shots)}")
if failed_list:
    print(_ascii_safe_log(f"   Failed: {failed_list}"))
print()
print(_ascii_safe_log(f"Output: {VAULT_DIR}"))
print()

print("Generated files:")
for f in sorted(VAULT_DIR.glob("*.mp4")):
    if not _validate_mp4(f):
        print(_ascii_safe_log(f"   [WARN] Invalid or unreadable MP4: {f.name}"))
        continue
    try:
        size_kb = f.stat().st_size / 1024
    except OSError as exc:
        print(_ascii_safe_log(
            f"   [WARN] Could not read MP4 size for {f.name}: {exc}"
        ))
        continue
    print(_ascii_safe_log(f"   [OK] {f.name} ({size_kb:.1f} KB)"))
print()
print("Next: Run 02b_generate_english_voice.py")
print()