"""Create topic- and config-driven metadata for generated Shorts."""

import json
import os
from datetime import datetime
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
CONFIG_PATH = Path(
    os.environ.get("SWC_CONFIG_PATH", str(REPO_ROOT / "factory" / "config_video2.yaml"))
)
SHORT_COUNT = int(os.environ.get("SWC_SHORTS_COUNT", "3"))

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
    raise SystemExit(f"ERROR: Package not found for topic slug {TOPIC_SLUG}")

package_file = candidates[-1]
output_dir = package_file.parent
with package_file.open("r", encoding="utf-8-sig") as stream:
    package = json.load(stream)
with CONFIG_PATH.open("r", encoding="utf-8-sig") as stream:
    config = yaml.safe_load(stream)

topic = package.get("topic", "").strip()
if not topic:
    raise ValueError("Package topic is missing; refusing to generate generic Shorts metadata")

shorts_dir = output_dir / "shorts"
meta_file = output_dir / "shorts_meta.txt"
channel_url = config["upload"].get("sub_confirmation_url", "")
long_url = os.environ.get("SWC_LONG_URL", "ADD_AFTER_UPLOAD")
hashtags = package.get("seo", {}).get("hashtags", [])
if not isinstance(hashtags, list) or not hashtags:
    raise ValueError("Package SEO hashtags are missing")
hashtags_text = " ".join(
    tag if str(tag).startswith("#") else f"#{tag}" for tag in hashtags
)

lines = [
    "=" * 65,
    "YOUTUBE SHORTS - UPLOAD METADATA",
    "=" * 65,
    f"Video: {topic}",
    f"Long-form: {long_url}",
    f"Channel: {channel_url}",
    "Generated: " + datetime.now().strftime("%Y-%m-%d %H:%M"),
    "=" * 65,
    "",
]

for index in range(1, SHORT_COUNT + 1):
    short_path = shorts_dir / f"short{index}.mp4"
    if not short_path.is_file() or short_path.stat().st_size == 0:
        raise FileNotFoundError(f"Expected Short is missing or empty: {short_path}")
    title = f"{topic} | Short {index}"
    description = (
        f"A short documentary excerpt about {topic}. "
        f"Watch the full documentary: {long_url}"
    )
    lines.extend(
        [
            f"--- SHORT {index} (file: {short_path.name}) ---",
            "",
            "TITLE:",
            title,
            "",
            "DESCRIPTION:",
            description,
            f"Subscribe: {channel_url}",
            "",
            hashtags_text + " #shorts",
            "",
        ]
    )

lines.extend(
    [
        "=" * 65,
        "UPLOAD CHECKLIST (per Short)",
        "=" * 65,
        "",
        "For each generated short: upload its matching MP4 and copy the title,",
        "description, and hashtags from the section above.",
        "",
    ]
)

temporary = meta_file.with_name(meta_file.name + ".tmp")
with temporary.open("w", encoding="utf-8", newline="\n") as stream:
    stream.write("\n".join(lines))
if not temporary.is_file() or temporary.stat().st_size == 0:
    raise IOError(f"Metadata write was empty: {temporary}")
temporary.replace(meta_file)
print(f"Created Shorts metadata for {SHORT_COUNT} clips: {meta_file}")
