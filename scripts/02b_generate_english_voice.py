"""
Generate ONLY English voice for US channel
Uses edge-tts with en-US-ChristopherNeural (best free male voice)
"""
import os
import asyncio
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from datetime import datetime
import edge_tts
import yaml

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_HELPERS.parent
sys.path.insert(0, str(FACTORY_HELPERS))
from utilities import log_api_call_from_env

# ============================================================
# FIND LATEST BUYBORROWDIE PACKAGE
# ============================================================
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = sorted(
    (p for p in WORKING.glob(f"*{TOPIC_SLUG}/documentary_package.json")
     if p.parent.name == TOPIC_SLUG or p.parent.name.endswith(f"_{TOPIC_SLUG}")),
    key=lambda p: p.parent.name,
)
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]

if not candidates:
    print("❌ DYNAMIC_TOPIC_FOLDER package not found")
    exit(1)

package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("🎙️  SWC ENGLISH VOICE GENERATOR")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

topic = package.get("topic", "")
script_text = package.get("script", {}).get("full_text", "")

if not script_text:
    print("❌ No script text found")
    exit(1)

word_count = len(script_text.split())
print(f"📌 Topic: {topic}")
print(f"📄 Words: {word_count}")
print()

# ============================================================
# VOICE SETTINGS
# ============================================================
CONFIG_PATH = Path(
    os.environ.get("SWC_CONFIG_PATH", str(REPO_ROOT / "factory" / "config_video2.yaml"))
)
try:
    with CONFIG_PATH.open("r", encoding="utf-8-sig") as config_stream:
        config = yaml.safe_load(config_stream)
except (OSError, yaml.YAMLError) as exc:
    raise SystemExit(f"Could not load voice config {CONFIG_PATH}: {exc}")

VOICE = config["voice"]["name"]
RATE = config["voice"]["rate"]
PITCH = config["voice"]["pitch"]
VOLUME = config["voice"].get("volume", "+0%")

print(f"🎤 Voice: {VOICE}")
print(f"⚡ Rate:  {RATE}")
print(f"🎵 Pitch: {PITCH}")
print()

# ============================================================
# TTS FUNCTION
# ============================================================
async def generate_tts(text, voice, rate, pitch, volume, output_path):
    communicate = edge_tts.Communicate(
        text, voice, rate=rate, pitch=pitch, volume=volume
    )
    await communicate.save(str(output_path))


def get_duration(path):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False
    )
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {probe.stderr[-300:]}")
    duration_seconds = float(probe.stdout.strip())
    if duration_seconds <= 0:
        raise ValueError(f"Generated voice has invalid duration: {duration_seconds}")
    return duration_seconds


# ============================================================
# GENERATE
# ============================================================
output_mp3 = output_dir / "voice_en.mp3"
temporary_mp3 = output_dir / "voice_en.partial.mp3"
cache_root = Path(
    os.environ.get("SWC_CACHE_DIR", str(REPO_ROOT / "factory" / "cache"))
) / "tts"
cache_key = hashlib.sha256(
    json.dumps(
        {
            "script": script_text,
            "voice": VOICE,
            "rate": RATE,
            "pitch": PITCH,
            "volume": VOLUME,
        },
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
).hexdigest()
cached_mp3 = cache_root / f"{cache_key}.mp3"

print("⏳ Generating English voice...")
print("   (This takes 1-3 minutes for 10-min script)")
print()

start = time.time()

try:
    if not shutil.which("ffprobe"):
        raise FileNotFoundError("ffprobe is not available on PATH")

    duration = None
    if cached_mp3.is_file() and cached_mp3.stat().st_size > 0:
        shutil.copy2(cached_mp3, temporary_mp3)
        try:
            duration = get_duration(temporary_mp3)
            print("   Cache hit: reusing voice audio for identical script and voice settings")
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            print(f"WARN: cached narration is invalid and will be regenerated: {exc}")
            temporary_mp3.unlink(missing_ok=True)
            cached_mp3.unlink()
    if duration is None:
        try:
            usage = log_api_call_from_env("edge-tts", "Communicate.save")
            if usage.get("warning"):
                print(
                    f"WARN: Edge TTS usage is "
                    f"{usage['calls_today']}/{usage['daily_limit']} daily calls")
        except (OSError, ValueError) as exc:
            print(f"WARN: Could not record TTS request usage: {exc}")
        asyncio.run(generate_tts(
            script_text,
            VOICE,
            RATE,
            PITCH,
            VOLUME,
            temporary_mp3
        ))

    if not temporary_mp3.is_file() or temporary_mp3.stat().st_size <= 0:
        raise IOError(f"Voice generation produced no audio: {temporary_mp3}")

    elapsed = time.time() - start
    if duration is None:
        duration = get_duration(temporary_mp3)

    if not cached_mp3.is_file():
        cache_root.mkdir(parents=True, exist_ok=True)
        cache_partial = cached_mp3.with_name(cached_mp3.name + ".tmp")
        shutil.copy2(temporary_mp3, cache_partial)
        if cache_partial.stat().st_size != temporary_mp3.stat().st_size:
            raise IOError("Voice cache copy has an unexpected size")
        cache_partial.replace(cached_mp3)

    temporary_mp3.replace(output_mp3)
    size_mb = output_mp3.stat().st_size / (1024 * 1024)

    print(f"✅ English voice generated!")
    print(f"   File: {output_mp3.name}")
    print(f"   Size: {size_mb:.1f} MB")
    print(f"   Time: {elapsed:.1f}s")

    print(f"   Duration: {duration/60:.2f} minutes")

except Exception as e:
    print(f"ERROR: voice generation failed ({type(e).__name__}): {e}")
    print(f"❌ Voice generation failed: {e}")
    if temporary_mp3.exists() and temporary_mp3.stat().st_size == 0:
        temporary_mp3.unlink()
    exit(1)

# ============================================================
# SAVE METADATA
# ============================================================
meta = {
    "topic": topic,
    "generated_at": datetime.now().isoformat(),
    "script_words": word_count,
    "voice": VOICE,
    "rate": RATE,
    "pitch": PITCH,
    "volume": VOLUME,
    "cache_key": cache_key,
    "file": "voice_en.mp3",
    "size_mb": round(size_mb, 2),
    "duration_seconds": round(duration, 2)
}

metadata_path = output_dir / "voice_meta.json"
metadata_tmp = metadata_path.with_name(metadata_path.name + ".tmp")
with open(metadata_tmp, "w", encoding="utf-8", newline="\n") as f:
    json.dump(meta, f, indent=2, ensure_ascii=False)
    f.write("\n")
if not metadata_tmp.is_file() or metadata_tmp.stat().st_size == 0:
    raise IOError(f"Voice metadata write was empty: {metadata_tmp}")
metadata_tmp.replace(metadata_path)

print()
print("=" * 74)
print("🎉 VOICE READY!")
print("=" * 74)
print()
print(f"📁 Folder: {output_dir}")
print(f"📄 Files:")
print(f"   ✓ voice_en.mp3")
print(f"   ✓ voice_meta.json")
print()
print(f"🎧 Audio preview:")
print(f"   start {output_mp3}")
print()
print("🚀 Next: Run 05b_multi_source_downloader.py for clips")
print()