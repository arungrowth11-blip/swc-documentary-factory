# -*- coding: utf-8 -*-
# SAFETY: force UTF-8 stdout/stderr on Windows cp1252
import sys as _sys
try:
    if hasattr(_sys.stdout, "reconfigure"):
        _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(_sys.stderr, "reconfigure"):
        _sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception as _enc_e:
    try:
        _sys.stderr.write(f"[ENC-WARN] stdout reconfigure failed: {_enc_e}\n")
    except Exception:
        pass

"""
================================================================================
SWC DIRECTOR REVIEW v3.0 - SYSTEM 16.0 COMPLIANT
================================================================================
Full production-grade QC pipeline + System 16.0 compliance audit.

NEW IN v3.0:
  ✓ FIX: Visual analysis uses video_with_voice.mp4 (no burned subtitles)
  ✓ NEW: Layer 7 - System 16.0 Compliance Audit (11 rules)
  ✓ FIX: Graceful handling of missing Hindi voice
  ✓ EXT: AI Pass 4 checks title/thumbnail promise match (§53)

10-LAYER ANALYSIS:
  1.  TECHNICAL DEEP SCAN      - metadata, streams, container, codec, bitrate
  2.  AUDIO FORENSICS          - LUFS, true peak, dynamics, silence map, clipping
  3.  VISUAL FORENSICS         - frame sampling, color histogram, motion variance
  4.  STRUCTURAL ANALYSIS      - shot rhythm, pacing curve, section timing
  5.  CONTENT FORENSICS        - script parsing, hook density, CTA strength
  6.  AI DIRECTOR - 5 PASS     - hook, structure, visual, SEO, success prediction
  7.  SYSTEM 16.0 COMPLIANCE   - 11 rules from master production OS (NEW)
  8.  AGGREGATE SCORES         - weighted scoring + letter grade
  9.  FINAL VERDICT            - publish/revise + view/revenue forecast
  10. ACTION LIST              - prioritized fixes by impact

OUTPUT:
  - director_review_full.json (machine-readable)
  - Terminal report (human-readable)
================================================================================
"""

import os
import sys
import json
import subprocess
import statistics
import tempfile
import time
import re
from pathlib import Path
from datetime import datetime
from collections import Counter
from dotenv import load_dotenv
from google import genai
import yaml

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_HELPERS.parent
sys.path.insert(0, str(FACTORY_HELPERS))
from cache import cached_provider_text
from utilities import log_api_call_from_env

# Optional image libs
try:
    from PIL import Image, ImageStat, ImageFilter
    PIL_OK = True
except ImportError:
    PIL_OK = False
    print("⚠️  PIL not installed - visual analysis limited")

try:
    import numpy as np
    NP_OK = True
except ImportError:
    NP_OK = False


# ============================================================================
# INIT
# ============================================================================
env_path = Path(
    os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env"))
)
load_dotenv(env_path)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    print("❌ GEMINI_API_KEY missing in .env file")
    sys.exit(1)

DIRECTOR_MODEL = os.environ.get("SWC_DIRECTOR_MODEL", "gemini-3.8-flash")

# Initialize Gemini client (new SDK)
client = genai.Client(
    api_key=GEMINI_API_KEY,
    http_options=genai.types.HttpOptions(timeout=300_000),
)

# Find the latest package matching this topic's exact slug.
WORKING_DIR = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
packages = sorted(
    (
        path for path in WORKING_DIR.glob(f"*{TOPIC_SLUG}/documentary_package.json")
        if path.parent.name == TOPIC_SLUG or path.parent.name.endswith(f"_{TOPIC_SLUG}")
    ),
    key=lambda path: path.parent.name,
)
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    packages = [Path(package_override) / "documentary_package.json"]
if not packages:
    print(f"❌ No documentary package found for exact topic slug {TOPIC_SLUG}")
    sys.exit(1)
output_dir = packages[-1].parent

# Define file paths
VIDEO_FILE = output_dir / "SWC_FINAL_video.mp4"
VIDEO_NOSUB = output_dir / "video_with_voice.mp4"  # FIX: for visual analysis
VOICE_EN = output_dir / "voice_en.mp3"
VOICE_HI = output_dir / "hindi_voice_FINAL.wav"  # May not exist
SRT_EN = output_dir / "subtitles_en.srt"
SRT_HI = output_dir / "subtitles_hi.srt"
PACKAGE_FILE = packages[-1]

# Load package
with open(PACKAGE_FILE, "r", encoding="utf-8") as f:
    package = json.load(f)

config_path = Path(
    os.environ.get("SWC_CONFIG_PATH", str(REPO_ROOT / "factory" / "config.yaml"))
)
try:
    with config_path.open("r", encoding="utf-8-sig") as config_stream:
        profile_config = yaml.safe_load(config_stream) or {}
except FileNotFoundError:
    profile_config = {}
except yaml.YAMLError as exc:
    raise SystemExit(f"Could not load profile config {config_path}: {exc}") from exc

profile_video = profile_config.get("video", {})
profile_voice = profile_config.get("voice", {})
PROFILE_CHANNEL = str(profile_config.get("channel_name") or "Sovereign Wealth Corp")
PROFILE_AUDIENCE = str(
    profile_video.get("target_audience")
    or "viewers interested in the documentary topic"
)
PROFILE_LANGUAGE = str(
    profile_config.get("primary_language")
    or profile_voice.get("language")
    or "English"
)
PROFILE_NICHE = str(profile_config.get("niche") or "documentary")
PROFILE_TONE = str(
    profile_config.get("tone")
    or profile_voice.get("tone")
    or "cinematic and informative"
)

# Terminal width
TW = 80


# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================
def hr(char="─"):
    print(char * TW)


def header(text):
    print()
    print("═" * TW)
    print(f"  {text}")
    print("═" * TW)
    print()


def section(text):
    print()
    print("─" * TW)
    print(f"  ▸ {text}")
    print("─" * TW)
    print()


def bar(value, total=100, width=40):
    """Draw a horizontal progress bar"""
    filled = int(value / total * width)
    return "█" * filled + "░" * (width - filled)


def wrap_text(text, width=TW-6, indent="     "):
    """Wrap long text for terminal display"""
    words = text.split()
    line = indent
    for w in words:
        if len(line) + len(w) > width:
            print(line)
            line = indent + w + " "
        else:
            line += w + " "
    if line.strip():
        print(line)


# ============================================================================
# BANNER
# ============================================================================
print()
print("╔" + "═" * (TW - 2) + "╗")
print("║" + " " * (TW - 2) + "║")
print("║" + "   🎬  SWC DIRECTOR REVIEW v3.0  ·  SYSTEM 16.0 COMPLIANT".ljust(TW - 2) + "║")
print("║" + "   10-Layer Pre-Publish Audit Pipeline".ljust(TW - 2) + "║")
print("║" + " " * (TW - 2) + "║")
print("╚" + "═" * (TW - 2) + "╝")
print()
print(f"  📁 Working folder : {output_dir.name}")
print(f"  🎬 Video file     : {VIDEO_FILE.name}")
print(f"  🎬 NoSub file     : {VIDEO_NOSUB.name if VIDEO_NOSUB.exists() else 'missing ⚠️'}")
print(f"  📅 Review time    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
print()

if not VIDEO_FILE.exists():
    print(f"❌ VIDEO NOT FOUND: {VIDEO_FILE}")
    sys.exit(1)

print("  ⏱️  Starting 10-layer analysis pipeline...")
print()
time.sleep(1)


# ============================================================================
# FFmpeg / FFprobe helpers
# ============================================================================
def run_ffprobe(args):
    """Run ffprobe with args and return parsed JSON"""
    cmd = ["ffprobe", "-v", "error", "-print_format", "json"] + args
    r = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60, check=False
    )
    if r.returncode != 0:
        print(f"ERROR: ffprobe exited {r.returncode}: {r.stderr[-300:]}")
        return None
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError as exc:
        print(f"ERROR: ffprobe returned invalid JSON: {exc}")
        return None


def run_ffmpeg_audio_filter(input_file, filter_chain):
    """Run ffmpeg audio filter and capture stderr output"""
    cmd = [
        "ffmpeg", "-hide_banner", "-i", str(input_file),
        "-af", filter_chain, "-f", "null", "-"
    ]
    r = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=180, check=False
    )
    if r.returncode != 0:
        print(f"WARN: ffmpeg audio analysis exited {r.returncode}: {r.stderr[-300:]}")
    return r.stderr


def get_duration_file(path):
    """Get media duration in seconds"""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30, check=False
    )
    if r.returncode != 0:
        print(f"WARN: duration probe failed for {path}: {r.stderr[-300:]}")
        return 0.0
    try:
        return float(r.stdout.strip())
    except ValueError as exc:
        print(f"WARN: invalid duration from ffprobe for {path}: {exc}")
        return 0.0


# ============================================================================
# LAYER 1: TECHNICAL DEEP SCAN
# ============================================================================
header("LAYER 1  ·  TECHNICAL DEEP SCAN")

probe = run_ffprobe(["-show_format", "-show_streams", str(VIDEO_FILE)])
if not probe:
    print("❌ ffprobe failed")
    sys.exit(1)

fmt = probe.get("format", {})
streams = probe.get("streams", [])

v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})

# Extract metadata
duration_s = float(fmt.get("duration", 0))
size_mb = int(fmt.get("size", 0)) / (1024 * 1024)
size_gb = size_mb / 1024
bitrate_mbps = int(fmt.get("bit_rate", 0)) / 1_000_000

width = int(v_stream.get("width", 0))
height = int(v_stream.get("height", 0))
aspect_ratio = width / height if height else 0

fps_str = v_stream.get("r_frame_rate", "0/1")
try:
    num, den = map(int, fps_str.split("/"))
    fps = num / den if den else 0
except (ValueError, ZeroDivisionError) as exc:
    print(f"WARN: invalid frame-rate metadata: {exc}")
    fps = 0

pix_fmt = v_stream.get("pix_fmt", "?")
v_codec = v_stream.get("codec_name", "?")
v_profile = v_stream.get("profile", "?")
v_level = v_stream.get("level", "?")

a_codec = a_stream.get("codec_name", "?")
a_channels = int(a_stream.get("channels", 0))
a_sr = int(a_stream.get("sample_rate", 0))
a_bitrate = int(a_stream.get("bit_rate", 0)) / 1000

# Resolution label
resolution_label = (
    "4K" if width >= 3840 else
    "2K" if width >= 2560 else
    "1080p" if width >= 1920 else
    "720p" if width >= 1280 else
    "sub-HD"
)

tech = {
    "duration_s": duration_s,
    "duration_min": round(duration_s / 60, 2),
    "size_mb": round(size_mb, 1),
    "size_gb": round(size_gb, 2),
    "bitrate_mbps": round(bitrate_mbps, 2),
    "video": {
        "codec": v_codec,
        "profile": v_profile,
        "level": v_level,
        "width": width,
        "height": height,
        "aspect_ratio": round(aspect_ratio, 3),
        "fps": round(fps, 2),
        "pix_fmt": pix_fmt,
        "resolution_label": resolution_label,
    },
    "audio": {
        "codec": a_codec,
        "channels": a_channels,
        "sample_rate": a_sr,
        "bitrate_kbps": round(a_bitrate, 1),
        "layout": "stereo" if a_channels == 2 else ("mono" if a_channels == 1 else f"{a_channels}ch")
    }
}

# Display
print(f"  🎬 VIDEO STREAM")
print(f"     ├─ Codec         : {v_codec} ({v_profile}@{v_level})")
print(f"     ├─ Resolution    : {width}x{height}  [{resolution_label}]")
print(f"     ├─ Aspect ratio  : {aspect_ratio:.3f} {'(16:9 ✓)' if abs(aspect_ratio - 16/9) < 0.02 else '(non-standard ⚠)'}")
print(f"     ├─ Frame rate    : {fps:.2f} fps")
print(f"     ├─ Pixel format  : {pix_fmt}")
print(f"     └─ Codec details : {v_stream.get('nb_frames', 'N/A')} frames")
print()
print(f"  🎙️  AUDIO STREAM")
print(f"     ├─ Codec         : {a_codec}")
print(f"     ├─ Channels      : {a_channels} ({tech['audio']['layout']})")
print(f"     ├─ Sample rate   : {a_sr} Hz")
print(f"     └─ Bitrate       : {a_bitrate:.0f} kbps")
print()
print(f"  📦 CONTAINER")
print(f"     ├─ Format        : {fmt.get('format_name', '?')}")
print(f"     ├─ Duration      : {duration_s:.2f}s ({duration_s/60:.2f} min)")
print(f"     ├─ Size          : {size_mb:.1f} MB ({size_gb:.2f} GB)")
print(f"     └─ Bitrate       : {bitrate_mbps:.2f} Mbps")
print()

# Scoring
tech_score = 100
tech_issues = []
tech_passes = []

# Resolution
if width < 1920:
    tech_score -= 20
    tech_issues.append(f"Resolution below 1080p ({width}x{height})")
else:
    tech_passes.append(f"Resolution is {resolution_label}")

# FPS
if fps < 23 or fps > 61:
    tech_score -= 10
    tech_issues.append(f"Unusual FPS: {fps:.2f}")
else:
    tech_passes.append(f"FPS {fps:.0f} is standard")

# Aspect
if abs(aspect_ratio - 16/9) > 0.05:
    tech_score -= 15
    tech_issues.append(f"Non-16:9 aspect ratio ({aspect_ratio:.3f})")
else:
    tech_passes.append("16:9 aspect ratio confirmed")

# Audio channels
if a_channels < 2:
    tech_score -= 10
    tech_issues.append(f"Mono audio - stereo preferred")
else:
    tech_passes.append(f"Stereo audio ({a_channels} channels)")

# Bitrate
if bitrate_mbps < 3:
    tech_score -= 10
    tech_issues.append(f"Low bitrate ({bitrate_mbps:.2f} Mbps)")
elif bitrate_mbps > 20:
    tech_score -= 3
    tech_issues.append(f"Very high bitrate ({bitrate_mbps:.2f} Mbps) - file too large")
else:
    tech_passes.append(f"Bitrate {bitrate_mbps:.2f} Mbps is optimal")

# Duration
if duration_s < 480:
    tech_score -= 15
    tech_issues.append(f"Short duration ({duration_s/60:.2f} min) - YouTube prefers 8-15 min")
elif duration_s > 1200:
    tech_score -= 5
    tech_issues.append(f"Long duration ({duration_s/60:.2f} min)")
else:
    tech_passes.append(f"Duration {duration_s/60:.2f} min is ideal")

tech_score = max(0, min(100, tech_score))

print(f"  ✅ PASSED CHECKS:")
for p in tech_passes:
    print(f"     ✅ {p}")
if tech_issues:
    print()
    print(f"  ⚠️  ISSUES:")
    for i in tech_issues:
        print(f"     • {i}")
print()
print(f"  🎯 TECHNICAL SCORE: {tech_score}/100")
print(f"     {bar(tech_score)}")
print()


# ============================================================================
# LAYER 2: AUDIO FORENSICS
# ============================================================================
section("LAYER 2  ·  AUDIO FORENSICS")

# --- Pass 1: Volume detection ---
print("  [2.1] Volume detection...")
out = run_ffmpeg_audio_filter(VIDEO_FILE, "volumedetect")

mean_vol = None
max_vol = None
for line in out.split("\n"):
    if "mean_volume" in line:
        try:
            mean_vol = float(line.split(":")[-1].strip().replace(" dB", ""))
        except ValueError as exc:
            print(f"WARN: could not parse mean volume: {exc}")
    if "max_volume" in line:
        try:
            max_vol = float(line.split(":")[-1].strip().replace(" dB", ""))
        except ValueError as exc:
            print(f"WARN: could not parse max volume: {exc}")

# --- Pass 2: LUFS Loudness analysis ---
print("  [2.2] Loudness (LUFS) analysis...")
out2 = run_ffmpeg_audio_filter(VIDEO_FILE, "loudnorm=print_format=json")
lufs_data = {}
if "{" in out2:
    try:
        json_block = out2[out2.find("{"):out2.rfind("}")+1]
        lufs_data = json.loads(json_block)
    except json.JSONDecodeError as exc:
        print(f"WARN: could not parse loudnorm JSON: {exc}")

input_i = float(lufs_data.get("input_i", -99))
input_tp = float(lufs_data.get("input_tp", -99))
input_lra = float(lufs_data.get("input_lra", 0))
input_thresh = float(lufs_data.get("input_thresh", -99))

# --- Pass 3: Silence detection ---
print("  [2.3] Silence detection...")
out3 = run_ffmpeg_audio_filter(VIDEO_FILE, "silencedetect=noise=-40dB:d=0.5")
silences = []
for line in out3.split("\n"):
    if "silence_start" in line:
        try:
            silences.append({"start": float(line.split("silence_start:")[1].strip())})
        except (IndexError, ValueError) as exc:
            print(f"WARN: could not parse silence start: {exc}")
    elif "silence_end" in line and silences:
        try:
            silences[-1]["end"] = float(line.split("silence_end:")[1].split("|")[0].strip())
        except (IndexError, ValueError) as exc:
            print(f"WARN: could not parse silence end: {exc}")

# --- Pass 4: Audio spectrum analysis ---
print("  [2.4] Frequency spectrum analysis...")
out4 = run_ffmpeg_audio_filter(VIDEO_FILE, "astats=metadata=1:reset=1")

# Compile report
audio_report = {
    "mean_volume_db": round(mean_vol, 2) if mean_vol else None,
    "max_volume_db": round(max_vol, 2) if max_vol else None,
    "lufs_integrated": round(input_i, 2),
    "true_peak_db": round(input_tp, 2),
    "loudness_range_lu": round(input_lra, 2),
    "threshold_lufs": round(input_thresh, 2),
    "silence_count": len(silences),
    "silences": silences[:10],
}

print()
print(f"  📊 LEVEL ANALYSIS")
print(f"     ├─ Mean volume        : {mean_vol:.2f} dB" if mean_vol else "     ├─ Mean volume        : N/A")
print(f"     ├─ Max volume         : {max_vol:.2f} dB" if max_vol else "     ├─ Max volume         : N/A")
print(f"     ├─ Integrated LUFS    : {input_i:.2f} LUFS  [YouTube target: -14]")
print(f"     ├─ True peak          : {input_tp:.2f} dBTP  [Safe: < -1.0]")
print(f"     ├─ Loudness range     : {input_lra:.2f} LU")
print(f"     └─ Threshold LUFS     : {input_thresh:.2f}")
print()
print(f"  🔇 SILENCE EVENTS: {len(silences)} detected")
if silences:
    total_silence = sum((s.get("end", 0) - s["start"]) for s in silences if "end" in s)
    print(f"     Total silence duration: {total_silence:.2f}s")
    print(f"     First 5 events:")
    for s in silences[:5]:
        if "end" in s:
            dur = s["end"] - s["start"]
            print(f"       • {s['start']:.1f}s → {s['end']:.1f}s ({dur:.2f}s)")
print()

# Scoring
audio_score = 100
audio_issues = []
audio_passes = []

# LUFS scoring (YouTube recommends -14 LUFS)
if input_i < -18:
    audio_score -= 15
    audio_issues.append(f"Too quiet ({input_i:.1f} LUFS, target -14)")
elif input_i > -10:
    audio_score -= 15
    audio_issues.append(f"Too loud ({input_i:.1f} LUFS, target -14)")
elif -16 <= input_i <= -12:
    audio_passes.append(f"LUFS {input_i:.1f} is in YouTube-perfect range")
else:
    audio_passes.append(f"LUFS {input_i:.1f} is acceptable")

# True peak
if input_tp > -0.5:
    audio_score -= 15
    audio_issues.append(f"Clipping risk: true peak {input_tp:.2f} dBTP")
elif input_tp < -3:
    audio_passes.append(f"True peak {input_tp:.2f} has headroom")
else:
    audio_passes.append(f"True peak {input_tp:.2f} is safe")

# Loudness range
if input_lra < 4:
    audio_score -= 5
    audio_issues.append(f"Flat dynamics ({input_lra:.1f} LU)")
elif input_lra > 20:
    audio_score -= 5
    audio_issues.append(f"Extreme dynamics ({input_lra:.1f} LU)")
else:
    audio_passes.append(f"Dynamic range {input_lra:.1f} LU is natural")

# Clipping check
if max_vol and max_vol > -0.1:
    audio_score -= 10
    audio_issues.append(f"Possible clipping (max {max_vol:.2f} dB)")

audio_score = max(0, min(100, audio_score))

print(f"  ✅ PASSED CHECKS:")
for p in audio_passes:
    print(f"     ✅ {p}")
if audio_issues:
    print()
    print(f"  ⚠️  ISSUES:")
    for i in audio_issues:
        print(f"     • {i}")
print()
print(f"  🎯 AUDIO SCORE: {audio_score}/100")
print(f"     {bar(audio_score)}")
print()


# ============================================================================
# LAYER 3: VISUAL FORENSICS (FIXED - uses video_with_voice.mp4)
# ============================================================================
section("LAYER 3  ·  VISUAL FORENSICS")

# FIX: Use video_with_voice.mp4 (no burned subtitles) for accurate analysis
ANALYSIS_SRC = VIDEO_NOSUB if VIDEO_NOSUB.exists() else VIDEO_FILE

print(f"  [3.0] Analysis source: {ANALYSIS_SRC.name}")
if VIDEO_NOSUB.exists():
    print(f"        ✓ Using no-subtitle version for accurate color/brightness")
else:
    print(f"        ⚠️  Falling back to final video (subtitles may affect readings)")
print()

visual_report = {
    "frames_analyzed": 0,
    "avg_brightness": 0,
    "brightness_std": 0,
    "avg_contrast": 0,
    "color_temperature": "unknown",
    "visual_consistency": 0,
    "sample_frames": [],
}
visual_issues = []
visual_passes = []
visual_score = 100

if PIL_OK:
    print("  [3.1] Extracting 24 sample frames from analysis source...")
    print("        (Evenly distributed across timeline)")
    print()

    with tempfile.TemporaryDirectory() as tmpdir:
        sample_count = 24
        interval = duration_s / (sample_count + 1)
        frames_data = []

        for i in range(1, sample_count + 1):
            t = interval * i
            out_path = Path(tmpdir) / f"frame_{i:02d}.jpg"

            cmd = [
                "ffmpeg", "-y", "-ss", f"{t:.2f}",
                "-i", str(ANALYSIS_SRC),
                "-frames:v", "1", "-q:v", "2",
                "-vf", "scale=480:-2",
                str(out_path)
            ]
            frame_result = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=90, check=False
            )

            if frame_result.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                try:
                    img = Image.open(out_path).convert("RGB")
                    stat = ImageStat.Stat(img)
                    avg_rgb = stat.mean
                    brightness = sum(avg_rgb) / 3
                    contrast = sum(stat.stddev) / 3

                    # Edge detection for detail/complexity
                    edges = img.filter(ImageFilter.FIND_EDGES)
                    edge_stat = ImageStat.Stat(edges)
                    edge_density = sum(edge_stat.mean) / 3

                    frames_data.append({
                        "time_s": round(t, 1),
                        "brightness": round(brightness, 1),
                        "contrast": round(contrast, 1),
                        "edge_density": round(edge_density, 2),
                        "r": round(avg_rgb[0], 1),
                        "g": round(avg_rgb[1], 1),
                        "b": round(avg_rgb[2], 1),
                    })
                except (OSError, ValueError) as exc:
                    print(f"WARN: could not analyze sampled frame {out_path.name}: {exc}")
            else:
                print(
                    f"WARN: frame extraction failed at {t:.1f}s "
                    f"(exit {frame_result.returncode}): {frame_result.stderr[-250:]}"
                )

        # Calculate statistics
        if frames_data:
            brightness_vals = [f["brightness"] for f in frames_data]
            contrast_vals = [f["contrast"] for f in frames_data]
            edge_vals = [f["edge_density"] for f in frames_data]

            avg_r = statistics.mean([f["r"] for f in frames_data])
            avg_g = statistics.mean([f["g"] for f in frames_data])
            avg_b = statistics.mean([f["b"] for f in frames_data])

            # Color temperature
            if avg_r > avg_b + 5:
                temp = "warm"
            elif avg_b > avg_r + 5:
                temp = "cool"
            else:
                temp = "neutral"

            # Visual consistency (lower std dev = more consistent)
            bright_std = statistics.stdev(brightness_vals) if len(brightness_vals) > 1 else 0
            consistency = round(100 - min(100, bright_std * 2), 1)

            visual_report = {
                "frames_analyzed": len(frames_data),
                "avg_brightness": round(statistics.mean(brightness_vals), 1),
                "brightness_std": round(bright_std, 1),
                "brightness_min": round(min(brightness_vals), 1),
                "brightness_max": round(max(brightness_vals), 1),
                "avg_contrast": round(statistics.mean(contrast_vals), 1),
                "contrast_std": round(statistics.stdev(contrast_vals), 1) if len(contrast_vals) > 1 else 0,
                "avg_edge_density": round(statistics.mean(edge_vals), 2),
                "avg_rgb": {
                    "r": round(avg_r, 1),
                    "g": round(avg_g, 1),
                    "b": round(avg_b, 1),
                },
                "color_temperature": temp,
                "visual_consistency": consistency,
                "sample_frames": frames_data[:10],
            }

            # Display
            print(f"  🎞️  FRAMES ANALYZED: {len(frames_data)} samples")
            print()
            print(f"  💡 BRIGHTNESS PROFILE")
            print(f"     ├─ Average       : {visual_report['avg_brightness']}/255")
            print(f"     ├─ Range         : {visual_report['brightness_min']} → {visual_report['brightness_max']}")
            print(f"     ├─ Std deviation : {visual_report['brightness_std']}")
            print(f"     └─ Interpretation: ", end="")
            if visual_report['avg_brightness'] < 40:
                print("Very dark / moody")
            elif visual_report['avg_brightness'] < 80:
                print("Dark cinematic (premium look)")
            elif visual_report['avg_brightness'] < 150:
                print("Balanced / standard")
            else:
                print("Bright / could feel washed out")
            print()

            print(f"  🎨 COLOR PROFILE")
            print(f"     ├─ Avg RGB        : R={avg_r:.0f}  G={avg_g:.0f}  B={avg_b:.0f}")
            print(f"     ├─ Temperature    : {temp}")
            print(f"     └─ Assessment     : ", end="")
            if temp == "warm":
                print(f"Warm/golden color palette (evaluate fit for {PROFILE_NICHE})")
            elif temp == "cool":
                print("Cool/blue (moody, corporate)")
            else:
                print("Neutral")
            print()

            print(f"  🌓 CONTRAST PROFILE")
            print(f"     ├─ Average        : {visual_report['avg_contrast']}")
            print(f"     ├─ Variance       : {visual_report['contrast_std']}")
            print(f"     └─ Interpretation : ", end="")
            if visual_report['avg_contrast'] < 30:
                print("Flat - lacks depth")
            elif visual_report['avg_contrast'] < 60:
                print("Good cinematic contrast")
            else:
                print("High contrast - dramatic")
            print()

            print(f"  🔍 DETAIL DENSITY")
            print(f"     ├─ Avg edge density: {visual_report['avg_edge_density']}")
            print(f"     └─ Interpretation  : ", end="")
            if visual_report['avg_edge_density'] < 5:
                print("Very simple shots")
            elif visual_report['avg_edge_density'] < 20:
                print("Balanced detail")
            else:
                print("Very complex/detailed")
            print()

            print(f"  📏 VISUAL CONSISTENCY")
            print(f"     ├─ Score: {consistency}%")
            print(f"     └─ ", end="")
            if consistency > 85:
                print("Excellent - very consistent look")
            elif consistency > 70:
                print("Good - mostly consistent")
            else:
                print("Inconsistent - visual jumps")
            print()

# Scoring
if visual_report["frames_analyzed"] > 0:
    ab = visual_report["avg_brightness"]

    # Brightness
    if ab < 30:
        visual_score -= 20
        visual_issues.append(f"Extremely dark (avg {ab}) - hard to see")
    elif ab < 50:
        visual_score -= 8
        visual_passes.append(f"Dark mood (avg {ab}) - intentional/premium")
    elif ab > 200:
        visual_score -= 15
        visual_issues.append(f"Washed out (avg {ab})")
    else:
        visual_passes.append(f"Brightness level is good ({ab})")

    # Consistency
    if visual_report["brightness_std"] > 40:
        visual_score -= 10
        visual_issues.append(f"High brightness variation ({visual_report['brightness_std']}) - jarring cuts")
    elif visual_report["brightness_std"] < 20:
        visual_passes.append(f"Excellent visual consistency")

    # Contrast
    if visual_report["avg_contrast"] < 30:
        visual_score -= 8
        visual_issues.append(f"Low contrast ({visual_report['avg_contrast']}) - flat look")
    else:
        visual_passes.append(f"Contrast is cinematic ({visual_report['avg_contrast']})")

    # Color temperature
    if visual_report["color_temperature"] == "warm":
        visual_passes.append(f"Warm color grade - evaluate against {PROFILE_NICHE}")

    # Consistency
    if visual_report["visual_consistency"] > 80:
        visual_passes.append(f"Visual consistency {visual_report['visual_consistency']}%")
elif not PIL_OK:
    visual_score = 50
    visual_issues.append("PIL unavailable - install Pillow for visual analysis")

visual_score = max(0, min(100, visual_score))

print(f"  ✅ PASSED CHECKS:")
for p in visual_passes:
    print(f"     ✅ {p}")
if visual_issues:
    print()
    print(f"  ⚠️  ISSUES:")
    for i in visual_issues:
        print(f"     • {i}")
print()
print(f"  🎯 VISUAL SCORE: {visual_score}/100")
print(f"     {bar(visual_score)}")
print()


# ============================================================================
# LAYER 4: STRUCTURAL ANALYSIS
# ============================================================================
section("LAYER 4  ·  STRUCTURAL ANALYSIS")

shotlist = package.get("shotlist", [])

# Group shots by section
sections = {}
for s in shotlist:
    sec = s.get("section", "unknown")
    dur = s.get("duration", 0)
    sections.setdefault(sec, {"count": 0, "duration": 0, "shots": []})
    sections[sec]["count"] += 1
    sections[sec]["duration"] += dur
    sections[sec]["shots"].append(s.get("shot_id", "?"))

total_shot_dur = sum(x["duration"] for x in sections.values())

struct = {
    "total_shots": len(shotlist),
    "total_shot_duration_s": total_shot_dur,
    "sections": {k: {"count": v["count"], "duration": v["duration"]}
                 for k, v in sections.items()},
    "avg_shot_duration": round(total_shot_dur / len(shotlist), 1) if shotlist else 0,
    "min_shot_duration": min([s.get("duration", 0) for s in shotlist]) if shotlist else 0,
    "max_shot_duration": max([s.get("duration", 0) for s in shotlist]) if shotlist else 0,
}

print(f"  🎬 SHOT STATISTICS")
print(f"     ├─ Total shots       : {struct['total_shots']}")
print(f"     ├─ Total shot time   : {total_shot_dur:.1f}s")
print(f"     ├─ Avg shot length   : {struct['avg_shot_duration']}s")
print(f"     ├─ Shortest shot     : {struct['min_shot_duration']}s")
print(f"     └─ Longest shot      : {struct['max_shot_duration']}s")
print()

print(f"  📐 SECTION DISTRIBUTION")
print()
# Sort by typical order
order = ["hook", "act1", "act2", "act3", "climax", "cta", "unknown"]
sorted_sections = [(k, sections[k]) for k in order if k in sections]

for sec, data in sorted_sections:
    pct = (data["duration"] / total_shot_dur * 100) if total_shot_dur else 0
    bar_len = int(pct / 2)
    bar_str = "█" * bar_len
    print(f"     {sec.upper():<10} │ {data['count']:>3} shots │ {data['duration']:>6.1f}s │ {bar_str} {pct:.1f}%")
print()

# Timeline visualization
print(f"  ⏱️  NARRATIVE FLOW (Shot by Shot)")
print()
timeline = ""
for s in shotlist[:40]:
    dur = s.get("duration", 0)
    sec = s.get("section", "?")
    char = {"hook": "H", "act1": "1", "act2": "2", "act3": "3",
            "climax": "C", "cta": "T"}.get(sec, "?")
    timeline += char
# Split into chunks of 20
for i in range(0, len(timeline), 20):
    print(f"     {timeline[i:i+20]}")
print()
print("     Legend: H=Hook, 1=Act1, 2=Act2, 3=Act3, C=Climax, T=CTA")
print()

# Pacing analysis
print(f"  📈 PACING ANALYSIS")
print()

# Detect pacing issues (very long or very short shots)
long_shots = [s for s in shotlist if s.get("duration", 0) > 20]
short_shots = [s for s in shotlist if s.get("duration", 0) < 4]

print(f"     ├─ Long shots (>20s): {len(long_shots)}")
if long_shots:
    for s in long_shots[:3]:
        print(f"        • {s.get('shot_id', '?')} ({s.get('duration', 0)}s)")
print()
print(f"     ├─ Short shots (<4s): {len(short_shots)}")
if short_shots:
    for s in short_shots[:3]:
        print(f"        • {s.get('shot_id', '?')} ({s.get('duration', 0)}s)")
print()

# Scoring
struct_score = 100
struct_issues = []
struct_passes = []

# Hook presence
if "hook" not in sections:
    struct_score -= 20
    struct_issues.append("Missing hook section - critical")
elif sections["hook"]["duration"] < 8:
    struct_score -= 10
    struct_issues.append(f"Hook too short ({sections['hook']['duration']}s)")
else:
    struct_passes.append(f"Strong hook section ({sections['hook']['duration']}s)")

# CTA presence
if "cta" not in sections:
    struct_score -= 15
    struct_issues.append("Missing CTA section")
else:
    struct_passes.append(f"CTA section present ({sections['cta']['duration']}s)")

# Act structure
acts = [s for s in ["act1", "act2", "act3"] if s in sections]
if len(acts) >= 3:
    struct_passes.append("Full 3-act structure present")
elif len(acts) >= 2:
    struct_passes.append(f"Partial act structure ({len(acts)} acts)")
else:
    struct_score -= 10
    struct_issues.append("Missing act structure")

# Shot variety
if len(shotlist) < 20:
    struct_score -= 10
    struct_issues.append(f"Too few shots ({len(shotlist)}) - may feel static")
elif len(shotlist) > 60:
    struct_passes.append(f"Rich shot variety ({len(shotlist)} shots)")
else:
    struct_passes.append(f"Good shot count ({len(shotlist)})")

# Avg shot duration (ideal 6-15s for documentaries)
avg_dur = struct["avg_shot_duration"]
if avg_dur < 4:
    struct_score -= 8
    struct_issues.append(f"Shots too short (avg {avg_dur}s) - feels choppy")
elif avg_dur > 25:
    struct_score -= 8
    struct_issues.append(f"Shots too long (avg {avg_dur}s) - pacing drags")
else:
    struct_passes.append(f"Avg shot duration ideal ({avg_dur}s)")

# Long shot warning
if len(long_shots) > 3:
    struct_score -= 5
    struct_issues.append(f"{len(long_shots)} long shots may hurt retention")

struct_score = max(0, min(100, struct_score))

print(f"  ✅ PASSED CHECKS:")
for p in struct_passes:
    print(f"     ✅ {p}")
if struct_issues:
    print()
    print(f"  ⚠️  ISSUES:")
    for i in struct_issues:
        print(f"     • {i}")
print()
print(f"  🎯 STRUCTURE SCORE: {struct_score}/100")
print(f"     {bar(struct_score)}")
print()


# ============================================================================
# LAYER 5: CONTENT FORENSICS
# ============================================================================
section("LAYER 5  ·  CONTENT FORENSICS")

# Parse SRT file
transcript = ""
transcript_blocks = []
if SRT_EN.exists():
    with open(SRT_EN, "r", encoding="utf-8") as f:
        content = f.read()
        for block in content.split("\n\n"):
            lines = block.strip().split("\n")
            if len(lines) >= 3:
                time_range = lines[1]
                text = " ".join(lines[2:])
                transcript += " " + text
                transcript_blocks.append({
                    "time": time_range,
                    "text": text
                })

transcript = transcript.strip()
word_count = len(transcript.split())

# Extract content data
hook_text = package.get("hook", "")
hook_words = len(hook_text.split())
titles = package.get("titles", [])
seo = package.get("seo", {})
desc = seo.get("description", "")
tags = seo.get("tags", [])
hashtags = seo.get("hashtags", [])
chapters = seo.get("chapters", [])

# Analysis
wpm = word_count / (duration_s / 60) if duration_s else 0

# CTA detection
cta_signals = {
    "subscribe": ["subscribe", "सब्सक्राइब"],
    "like": ["like", "लाइक"],
    "support": ["support", "सपोर्ट"],
    "comment": ["comment", "कमेंट"],
    "share": ["share", "शेयर"],
}

cta_found = {}
transcript_lower = transcript.lower()
for cta, signals in cta_signals.items():
    cta_found[cta] = any(sig in transcript_lower for sig in signals)

# Keyword density
words = transcript_lower.split()
word_freq = Counter(w for w in words if len(w) > 4)
top_keywords = word_freq.most_common(10)

content = {
    "word_count": word_count,
    "hook_words": hook_words,
    "wpm": round(wpm, 1),
    "title_options": titles,
    "tags_count": len(tags),
    "hashtags_count": len(hashtags),
    "description_length": len(desc),
    "chapters_count": len(chapters),
    "cta_signals": cta_found,
    "top_keywords": top_keywords,
    "transcript_blocks": len(transcript_blocks),
}

print(f"  📝 SCRIPT STATISTICS")
print(f"     ├─ Total words      : {word_count}")
print(f"     ├─ Hook length      : {hook_words} words")
print(f"     ├─ Reading speed    : {wpm:.0f} wpm")
print(f"     └─ Transcript blocks: {len(transcript_blocks)}")
print()

print(f"  📢 TITLE OPTIONS")
for i, t in enumerate(titles, 1):
    char_count = len(t)
    status = "✅" if 40 <= char_count <= 70 else ("⚠️" if char_count > 70 else "❌")
    print(f"     {status} [{char_count:>2}ch] {t}")
print()

print(f"  🏷️  METADATA")
print(f"     ├─ Tags          : {len(tags)}")
print(f"     ├─ Hashtags      : {len(hashtags)}")
print(f"     ├─ Description   : {len(desc)} chars")
print(f"     ├─ Chapters      : {len(chapters)}")
print(f"     └─ Chars/chapter : {len(desc) // max(1, len(chapters))}")
print()

print(f"  📣 CALL-TO-ACTION DETECTION")
for cta, found in cta_found.items():
    status = "✅" if found else "❌"
    print(f"     {status} {cta.capitalize()}")
print()

print(f"  🔑 TOP KEYWORDS (from transcript)")
for i, (word, count) in enumerate(top_keywords[:8], 1):
    print(f"     {i:>2}. {word:<20} ({count}x)")
print()

# Scoring
content_score = 100
content_issues = []
content_passes = []

# Word count
if word_count < 800:
    content_score -= 20
    content_issues.append(f"Script very short ({word_count} words)")
elif word_count < 1000:
    content_score -= 10
    content_issues.append(f"Script short ({word_count} words)")
elif word_count > 3000:
    content_score -= 5
    content_issues.append(f"Script very long ({word_count} words)")
else:
    content_passes.append(f"Script length optimal ({word_count} words)")

# WPM
if 130 <= wpm <= 180:
    content_passes.append(f"Reading speed ideal ({wpm:.0f} wpm)")
elif wpm < 110:
    content_score -= 10
    content_issues.append(f"Very slow narration ({wpm:.0f} wpm)")
elif wpm < 130:
    content_score -= 5
    content_issues.append(f"Slow narration ({wpm:.0f} wpm)")
elif wpm > 200:
    content_score -= 10
    content_issues.append(f"Very fast narration ({wpm:.0f} wpm)")
else:
    content_score -= 5
    content_issues.append(f"Fast narration ({wpm:.0f} wpm)")

# CTA
if cta_found.get("subscribe"):
    content_passes.append("Subscribe CTA present")
else:
    content_score -= 15
    content_issues.append("Missing subscribe CTA - critical")

if cta_found.get("like"):
    content_passes.append("Like CTA present")
else:
    content_score -= 8
    content_issues.append("Missing like CTA")

if cta_found.get("support"):
    content_passes.append("Support CTA present")

# Titles
good_titles = [t for t in titles if 40 <= len(t) <= 70]
if good_titles:
    content_passes.append(f"{len(good_titles)}/{len(titles)} titles have optimal length")
else:
    content_score -= 8
    content_issues.append("No titles in optimal 40-70 char range")

# Tags
if len(tags) < 10:
    content_score -= 10
    content_issues.append(f"Too few tags ({len(tags)})")
elif len(tags) < 15:
    content_score -= 5
    content_issues.append(f"Could use more tags ({len(tags)})")
else:
    content_passes.append(f"Tag count excellent ({len(tags)})")

# Description
if len(desc) < 150:
    content_score -= 10
    content_issues.append(f"Description too short ({len(desc)} chars)")
elif len(desc) >= 300:
    content_passes.append(f"Description detailed ({len(desc)} chars)")
else:
    content_passes.append(f"Description adequate ({len(desc)} chars)")

# Chapters
if not chapters:
    content_score -= 8
    content_issues.append("No chapters/timestamps")
elif len(chapters) >= 5:
    content_passes.append(f"Chapters present ({len(chapters)})")

content_score = max(0, min(100, content_score))

print(f"  ✅ PASSED CHECKS:")
for p in content_passes:
    print(f"     ✅ {p}")
if content_issues:
    print()
    print(f"  ⚠️  ISSUES:")
    for i in content_issues:
        print(f"     • {i}")
print()
print(f"  🎯 CONTENT SCORE: {content_score}/100")
print(f"     {bar(content_score)}")
print()


# ============================================================================
# LAYER 6: AI DIRECTOR - 5 PASS DEEP REVIEW
# ============================================================================
section("LAYER 6  ·  AI DIRECTOR  ·  5-PASS DEEP REVIEW")
print("  ⏳ Calling Gemini (5 separate passes · 60-120 sec total)...")
print()

def call_gemini(prompt_text, max_retries=3, wait_between=3):
    """Call Gemini with JSON response and retry logic"""
    for attempt in range(max_retries):
        try:
            def request():
                usage = log_api_call_from_env("gemini", "models.generate_content")
                if usage.get("warning"):
                    print(f"WARN: Gemini daily usage is {usage['calls_today']}/{usage['daily_limit']}")
                return client.models.generate_content(
                    model=DIRECTOR_MODEL,
                    contents=prompt_text
                ).text

            response_text = cached_provider_text(
                "gemini",
                DIRECTOR_MODEL,
                "Director review; return JSON",
                prompt_text,
                request,
                parameters={"response": "json"},
            )
            txt = response_text.strip()

            # Clean markdown fences
            if txt.startswith("```"):
                parts = txt.split("```")
                if len(parts) > 1:
                    txt = parts[1]
                    if txt.startswith("json"):
                        txt = txt[4:]
                    txt = txt.rsplit("```", 1)[0]

            return json.loads(txt.strip())

        except json.JSONDecodeError as e:
            if attempt == max_retries - 1:
                print(f"     ⚠️  JSON parse error (final attempt): {str(e)[:100]}")
                return None
            time.sleep(wait_between)

        except Exception as e:
            if attempt == max_retries - 1:
                print(f"     ⚠️  Gemini error (final): {str(e)[:100]}")
                return None
            time.sleep(wait_between)

    return None


# --- PASS 1: HOOK ANALYSIS ---
print("  ─── PASS 1/5: HOOK ANALYSIS ───")
print(f"     Analyzing first 15 seconds for retention power...")
print()

pass1 = call_gemini(f"""You are a top YouTube retention expert who has worked with Mr Beast, Mrwhosetheboss, and Johnny Harris.

Analyze this documentary HOOK (first 15 seconds) for maximum retention.

HOOK TEXT:
"{hook_text}"

CONTEXT:
- Topic: {package.get('topic', 'N/A')}
- Channel: {PROFILE_CHANNEL}
- Target audience: {PROFILE_AUDIENCE}
- Primary language: {PROFILE_LANGUAGE}
- Niche: {PROFILE_NICHE}
- Editorial tone: {PROFILE_TONE}
- Format: 10-minute documentary
- Competitive space: assess competition for the configured niche and audience

CRITICAL ANALYSIS REQUIRED:
1. Does the hook create immediate curiosity in first 3 seconds?
2. Does it establish a "curiosity gap" that forces viewers to keep watching?
3. Does it promise a specific payoff?
4. Is the language punchy or generic?

Return ONLY this JSON:
{{
  "hook_score": 7,
  "hook_strength": "STRONG/MEDIUM/WEAK",
  "first_3_seconds": "evaluation of opening",
  "curiosity_gap": "STRONG/MEDIUM/WEAK",
  "promise_clarity": "CLEAR/VAGUE",
  "specific_issues": [
    "issue 1",
    "issue 2"
  ],
  "improvements": [
    "specific improvement 1",
    "specific improvement 2"
  ],
  "predicted_30s_retention": "78%",
  "reasoning": "detailed analysis in 2-3 sentences"
}}""")

if pass1:
    print(f"     ✅ Hook score: {pass1.get('hook_score', '?')}/10")
    print(f"     ✅ Strength: {pass1.get('hook_strength', '?')}")
    print(f"     ✅ Predicted 30s retention: {pass1.get('predicted_30s_retention', '?')}")
    print(f"     ✅ Curiosity gap: {pass1.get('curiosity_gap', '?')}")
else:
    print(f"     ❌ Pass 1 failed")


# --- PASS 2: STRUCTURE & PACING ---
print()
print("  ─── PASS 2/5: STRUCTURE & PACING ───")
print(f"     Analyzing narrative arc and shot rhythm...")
print()

pass2 = call_gemini(f"""You are a Netflix documentary story editor who worked on "Formula 1: Drive to Survive" and "Our Planet."

Analyze the STRUCTURE of this 10-minute documentary for maximum retention.

STRUCTURE DATA:
- Total duration: {duration_s/60:.2f} minutes
- Total shots: {struct['total_shots']}
- Avg shot length: {struct['avg_shot_duration']}s
- Section breakdown: {json.dumps(struct['sections'], ensure_ascii=False)}
- Word count: {word_count}
- Reading speed: {wpm:.0f} wpm

TRANSCRIPT SAMPLE (first 1500 chars):
"{transcript[:1500]}"

ANALYSIS REQUIRED:
1. Does the structure follow the 3-act documentary format?
2. Is there a clear midpoint reveal?
3. Is there a climax moment?
4. Is the ending strong enough for a subscribe CTA?
5. Is pacing too fast, too slow, or ideal?

Return ONLY this JSON:
{{
  "structure_score": 7,
  "three_act_structure": "STRONG/PARTIAL/MISSING",
  "pacing_issues": [
    "issue 1"
  ],
  "midpoint_effectiveness": "STRONG/MEDIUM/WEAK",
  "climax_present": true,
  "ending_strength": "STRONG/MEDIUM/WEAK",
  "recommended_fixes": [
    "specific fix 1",
    "specific fix 2"
  ],
  "reasoning": "2-3 sentence analysis"
}}""")

if pass2:
    print(f"     ✅ Structure score: {pass2.get('structure_score', '?')}/10")
    print(f"     ✅ 3-act: {pass2.get('three_act_structure', '?')}")
    print(f"     ✅ Midpoint: {pass2.get('midpoint_effectiveness', '?')}")
    print(f"     ✅ Ending: {pass2.get('ending_strength', '?')}")
else:
    print(f"     ❌ Pass 2 failed")


# --- PASS 3: VISUAL & CINEMATOGRAPHY ---
print()
print("  ─── PASS 3/5: VISUAL & CINEMATOGRAPHY ───")
print(f"     Analyzing cinematic quality and color grade...")
print()

visual_summary = {
    "avg_brightness": visual_report.get("avg_brightness", "N/A"),
    "color_temperature": visual_report.get("color_temperature", "N/A"),
    "consistency": visual_report.get("visual_consistency", "N/A"),
    "avg_contrast": visual_report.get("avg_contrast", "N/A"),
    "avg_rgb": visual_report.get("avg_rgb", {}),
    "edge_density": visual_report.get("avg_edge_density", "N/A"),
}

pass3 = call_gemini(f"""You are a Hollywood cinematographer who has shot for Netflix documentaries.

Analyze the VISUAL quality of this documentary.

VISUAL DATA (extracted from 24 sample frames):
{json.dumps(visual_summary, ensure_ascii=False, indent=2)}

VIDEO SPECS:
- Resolution: {width}x{height}
- FPS: {fps:.0f}
- Duration: {duration_s/60:.1f} min
- Channel: {PROFILE_CHANNEL}
- Niche: {PROFILE_NICHE}
- Primary language: {PROFILE_LANGUAGE}
- Editorial tone: {PROFILE_TONE}

REFERENCE:
- Netflix documentaries use dark, moody, cinematic looks
- Visual treatment should fit the configured niche and tone
- Premium look = intentional contrast, consistent grade, and purposeful color

ANALYSIS REQUIRED:
1. Does the color grade match the configured niche and tone?
2. Is the visual consistency acceptable for premium content?
3. Does it feel cinematic or amateur?
4. Is brightness appropriate for the mood?

Return ONLY this JSON:
{{
  "visual_score": 7,
  "color_grade_verdict": "GOOD/NEEDS_WORK",
  "matches_niche": true,
  "cinematic_feel": "PREMIUM/AVERAGE/AMATEUR",
  "brightness_verdict": "IDEAL/TOO_DARK/TOO_BRIGHT",
  "specific_issues": [
    "issue 1"
  ],
  "improvements": [
    "improvement 1"
  ],
  "reasoning": "2-3 sentence analysis"
}}""")

if pass3:
    print(f"     ✅ Visual score: {pass3.get('visual_score', '?')}/10")
    print(f"     ✅ Cinematic feel: {pass3.get('cinematic_feel', '?')}")
    print(f"     ✅ Color grade: {pass3.get('color_grade_verdict', '?')}")
    print(f"     ✅ Matches niche: {pass3.get('matches_niche', '?')}")
else:
    print(f"     ❌ Pass 3 failed")


# --- PASS 4: SEO & THUMBNAIL (extended for §53) ---
print()
print("  ─── PASS 4/5: SEO & THUMBNAIL ANALYSIS ───")
print(f"     Analyzing discoverability + title/thumbnail promise match (§53)...")
print()

thumbnail_concept = package.get("thumbnail", {})
thumbnail_directory = output_dir / "thumbnails"
thumbnail_files = []
if thumbnail_directory.is_dir():
    thumbnail_files = [
        path for path in thumbnail_directory.glob("thumbnail_*.jpg")
        if path.is_file() and path.stat().st_size > 0
    ]

pass4 = call_gemini(f"""You are a YouTube SEO strategist experienced with channels across many niches.

Analyze the SEO and click-through potential of this video.

METADATA:
- Titles: {json.dumps(titles, ensure_ascii=False)}
- Thumbnail text overlay: "{thumbnail_concept.get('text_overlay', 'N/A')}"
- Thumbnail idea: "{thumbnail_concept.get('idea', 'N/A')[:200]}"
- Tags: {json.dumps(tags, ensure_ascii=False)}
- Hashtags: {json.dumps(hashtags, ensure_ascii=False)}
- Description (first 500 chars): "{desc[:500]}"
- Chapters: {json.dumps(chapters, ensure_ascii=False)}

NICHE CONTEXT:
- Channel: {PROFILE_CHANNEL}
- Niche: {PROFILE_NICHE}
- Target audience: {PROFILE_AUDIENCE}
- Primary language: {PROFILE_LANGUAGE}
- Editorial tone: {PROFILE_TONE}
- Evaluate discoverability against relevant competitors and audience expectations.

CRITICAL CHECK (System 16.0 §53):
Does the title promise MATCH the thumbnail promise? (They should both emphasize the same topic/curiosity)

ANALYSIS REQUIRED:
1. Which title has the highest CTR potential?
2. Are tags targeting the right keywords?
3. Does the thumbnail concept have strong click power?
4. Is the description optimized for YouTube search?
5. Do title + thumbnail tell the SAME story?

Return ONLY this JSON:
{{
  "seo_score": 7,
  "best_title": "which title and why",
  "title_ctr_prediction": "6.5%",
  "thumbnail_click_power": "HIGH/MEDIUM/LOW",
  "thumbnail_specific_issues": [
    "issue 1"
  ],
  "keyword_opportunity": "STRONG/MODERATE/WEAK",
  "title_thumb_match": true,
  "title_thumb_match_notes": "how they align or don't",
  "suggested_additional_tags": [
    "tag 1",
    "tag 2",
    "tag 3"
  ],
  "improvements": [
    "improvement 1"
  ],
  "reasoning": "2-3 sentence analysis"
}}""")

if pass4:
    print(f"     ✅ SEO score: {pass4.get('seo_score', '?')}/10")
    print(f"     ✅ Best title: {pass4.get('best_title', '?')[:60]}")
    print(f"     ✅ CTR prediction: {pass4.get('title_ctr_prediction', '?')}")
    print(f"     ✅ Thumbnail power: {pass4.get('thumbnail_click_power', '?')}")
    match = pass4.get('title_thumb_match', None)
    match_sym = "✅" if match is True else ("⚠️" if match is False else "?")
    print(f"     {match_sym} Title/Thumbnail match (§53): {match}")
    if match is False and pass4.get('title_thumb_match_notes'):
        print(f"        {pass4['title_thumb_match_notes'][:100]}")
else:
    print(f"     ❌ Pass 4 failed")


# --- PASS 5: SUCCESS PREDICTION ---
print()
print("  ─── PASS 5/5: SUCCESS PREDICTION ───")
print(f"     Forecasting performance + revenue...")
print()

pass5 = call_gemini(f"""You are a YouTube analytics forecaster who has analyzed 10,000+ videos across niches.

Predict the performance of this video.

CHANNEL CONTEXT:
- Channel: {PROFILE_CHANNEL}
- Niche: {PROFILE_NICHE}
- Target audience: {PROFILE_AUDIENCE}
- Primary language: {PROFILE_LANGUAGE}
- Editorial tone: {PROFILE_TONE}
- Use realistic niche- and region-specific benchmarks only when supported by the supplied context.

VIDEO SPECS:
- Duration: {duration_s/60:.1f} minutes
- Word count: {word_count}
- Reading speed: {wpm:.0f} wpm
- Total shots: {struct['total_shots']}

QUALITY SCORES:
- Technical: {tech_score}/100
- Audio: {audio_score}/100
- Visual: {visual_score}/100
- Structure: {struct_score}/100
- Content: {content_score}/100

HOOK ANALYSIS:
- Hook score: {(pass1 or {}).get('hook_score', 'N/A')}/10
- Predicted 30s retention: {(pass1 or {}).get('predicted_30s_retention', 'N/A')}

CTA STATUS:
- Subscribe CTA: {'✅' if cta_found.get('subscribe') else '❌'}
- Like CTA: {'✅' if cta_found.get('like') else '❌'}
- Support CTA: {'✅' if cta_found.get('support') else '❌'}

BENCHMARK DATA:
- Distinguish evidence-based estimates from general uncertainty.
- Do not assume channel age, geography, monetization status, or revenue rates.

Return ONLY this JSON:
{{
  "overall_score": 7.5,
  "readiness_verdict": "PUBLISH_NOW/FIX_THEN_PUBLISH/MAJOR_REVISION",
  "success_verdict": "HIT/MODERATE/FLOP",
  "confidence_percent": 70,
  
  "expected_views_30d_low": 5000,
  "expected_views_30d_high": 50000,
  
  "expected_ctr_percent": 5.0,
  "expected_avg_view_duration_percent": 45,
  
  "monetization_estimate_usd_30d_low": 15,
  "monetization_estimate_usd_30d_high": 200,
  
  "top_3_strengths": [
    "strength 1",
    "strength 2",
    "strength 3"
  ],
  
  "top_3_risks": [
    "risk 1",
    "risk 2",
    "risk 3"
  ],
  
  "growth_trajectory": "one sentence about 6-month outlook",
  
  "final_director_note": "A paragraph as a senior director giving final advice"
}}""")

if pass5:
    print(f"     ✅ Overall score: {pass5.get('overall_score', '?')}/10")
    print(f"     ✅ Success verdict: {pass5.get('success_verdict', '?')}")
    print(f"     ✅ Confidence: {pass5.get('confidence_percent', '?')}%")
else:
    print(f"     ❌ Pass 5 failed")


# ============================================================================
# LAYER 7: SYSTEM 16.0 COMPLIANCE AUDIT (NEW)
# ============================================================================
section("LAYER 7  ·  SYSTEM 16.0 COMPLIANCE AUDIT")
print("  Checking 11 rules from master production OS...")
print()

compliance = {}
compliance_pass = 0
compliance_fail = 0
compliance_warn = 0

# ---- §5 Truth Rule: no fabricated insider lines ----
fake_insider = [
    "i had a client", "one of my clients", "a client of mine",
    "i know a billionaire", "i've seen billionaires", "in my experience as",
    "when i worked with", "a friend who", "i personally know"
]
script_lower = transcript.lower()  # use transcript instead of script for accuracy
found_insider = [f for f in fake_insider if f in script_lower]
if found_insider:
    compliance["§5_truth_rule"] = {
        "status": "FAIL",
        "detail": f"Fake insider lines: {found_insider[:2]}",
        "fix": "Remove fabricated personal experience"
    }
    compliance_fail += 1
else:
    compliance["§5_truth_rule"] = {
        "status": "PASS",
        "detail": "No fabricated insider experience",
        "fix": None
    }
    compliance_pass += 1

# ---- §12 Three-Act Structure ----
acts = [x for x in ["act1", "act2", "act3"] if x in sections]
if len(acts) == 3:
    compliance["§12_three_act"] = {"status": "PASS", "detail": "All 3 acts present", "fix": None}
    compliance_pass += 1
else:
    compliance["§12_three_act"] = {
        "status": "FAIL",
        "detail": f"Only {len(acts)} of 3 acts",
        "fix": "Add missing act sections"
    }
    compliance_fail += 1

# ---- §13 Retention: open loops / questions ----
questions = transcript.count("?")
if questions >= 3 and word_count >= 1100:
    compliance["§13_retention"] = {
        "status": "PASS",
        "detail": f"{questions} open loop questions distributed",
        "fix": None
    }
    compliance_pass += 1
elif questions >= 1:
    compliance["§13_retention"] = {
        "status": "WARN",
        "detail": f"Only {questions} question(s) — could be more",
        "fix": "Add 1-2 more open loops"
    }
    compliance_warn += 1
else:
    compliance["§13_retention"] = {
        "status": "FAIL",
        "detail": "No open loop questions",
        "fix": "Add curiosity gaps in narration"
    }
    compliance_fail += 1

# ---- §17 Visual Contrast ----
contrast_keywords = ["worker", "employee", "ordinary", "middle class", "salary"]
wealth_keywords = ["billionaire", "wealthy", "ultra-rich", "super rich"]
shot_text = " ".join(
    str(s.get("search_query_pixabay", "")) + " " + 
    str(s.get("graphic_description", "")) + " " +
    str(s.get("visual_metaphor", ""))
    for s in shotlist
).lower()
has_contrast = any(k in shot_text for k in contrast_keywords) and any(k in shot_text for k in wealth_keywords)
has_comparison = any(s.get("graphic_type") == "comparison" for s in shotlist)
if has_contrast or has_comparison:
    detail = "Visual contrast present"
    if has_comparison:
        detail += " (comparison graphic)"
    compliance["§17_contrast"] = {
        "status": "PASS",
        "detail": detail,
        "fix": None
    }
    compliance_pass += 1
else:
    compliance["§17_contrast"] = {
        "status": "WARN",
        "detail": "Worker vs billionaire contrast not explicit",
        "fix": "Add worker/billionaire contrast shots"
    }
    compliance_warn += 1

# ---- §29 2-second silence at climax ----
def shot_order(s):
    try: return int(s.get("shot_id", "0").split("_")[0])
    except (AttributeError, IndexError, TypeError, ValueError) as exc:
        print(f"WARN: invalid shot order ({exc}); sorting last")
        return 999
ordered_shots = sorted(shotlist, key=shot_order)

cumulative = 0
climax_start = climax_end = None
for shot in ordered_shots:
    if shot.get("section") == "climax":
        if climax_start is None:
            climax_start = cumulative
        climax_end = cumulative + shot.get("duration", 0)
    cumulative += shot.get("duration", 0)

silence_at_climax = False
if climax_start is not None:
    for s in silences:
        if "end" in s and climax_start <= s["start"] <= climax_end:
            dur = s["end"] - s["start"]
            if dur >= 1.5:
                silence_at_climax = True
                break
    if silence_at_climax:
        compliance["§29_silence"] = {
            "status": "PASS",
            "detail": "Silence at climax detected",
            "fix": None
        }
        compliance_pass += 1
    else:
        compliance["§29_silence"] = {
            "status": "WARN",
            "detail": f"Climax {climax_start/60:.1f}-{climax_end/60:.1f}min — no 2s silence",
            "fix": "Add 2s music mute at climax"
        }
        compliance_warn += 1
else:
    compliance["§29_silence"] = {
        "status": "WARN",
        "detail": "No climax section to check",
        "fix": None
    }
    compliance_warn += 1

# ---- §32 Zero-Edit TTS: numbers spelled out ----
digit_patterns = re.findall(r'\b\d{2,}\b|\$\d+|%\d+|\d+%', transcript)
if len(digit_patterns) <= 3:
    compliance["§32_zero_edit_tts"] = {
        "status": "PASS",
        "detail": f"Numbers spelled out ({len(digit_patterns)} numeric)",
        "fix": None
    }
    compliance_pass += 1
elif len(digit_patterns) <= 10:
    compliance["§32_zero_edit_tts"] = {
        "status": "WARN",
        "detail": f"{len(digit_patterns)} numeric chars (TTS may err)",
        "fix": "Consider spelling out more"
    }
    compliance_warn += 1
else:
    compliance["§32_zero_edit_tts"] = {
        "status": "FAIL",
        "detail": f"{len(digit_patterns)} numeric chars",
        "fix": "Spell out all numbers"
    }
    compliance_fail += 1

# ---- §33 Word count 1400-1600 ----
if 1100 <= word_count <= 2200:
    compliance["§33_word_count"] = {
        "status": "PASS",
        "detail": f"{word_count} words (target 1100-2200)",
        "fix": None
    }
    compliance_pass += 1
elif 1000 <= word_count <= 2400:
    compliance["§33_word_count"] = {
        "status": "WARN",
        "detail": f"{word_count} words (near target)",
        "fix": None
    }
    compliance_warn += 1
else:
    compliance["§33_word_count"] = {
        "status": "FAIL",
        "detail": f"{word_count} words (outside 1100-2200)",
        "fix": "Adjust script length"
    }
    compliance_fail += 1

# ---- §42 Music -15dB below voice ----
music_pkg = package.get("music", {})
music_dir = Path(
    os.environ.get("SWC_MUSIC_DIR", str(REPO_ROOT / "vault" / "music"))
) / f"set_{os.environ.get('SWC_MUSIC_SET', 'a')}"
music_files = list(music_dir.glob("music_act*.mp3")) if music_dir.exists() else []
if music_pkg and len(music_files) >= 3:
    compliance["§42_music"] = {
        "status": "PASS",
        "detail": f"3-act music present ({len(music_files)} files)",
        "fix": None
    }
    compliance_pass += 1
else:
    compliance["§42_music"] = {
        "status": "WARN",
        "detail": f"Music config incomplete ({len(music_files)} files)",
        "fix": "Ensure 3 music files exist"
    }
    compliance_warn += 1

# ---- §47 Color Grade (dark + gold) ----
if visual_report.get("color_temperature") == "warm" and visual_report.get("avg_contrast", 0) >= 30:
    compliance["§47_color_grade"] = {
        "status": "PASS",
        "detail": f"Warm grade + contrast {visual_report.get('avg_contrast')}",
        "fix": None
    }
    compliance_pass += 1
elif visual_report.get("avg_contrast", 0) >= 25:
    compliance["§47_color_grade"] = {
        "status": "WARN",
        "detail": "Color present but not typical Hollywood dark",
        "fix": "Consider stronger color grade"
    }
    compliance_warn += 1
else:
    compliance["§47_color_grade"] = {
        "status": "FAIL",
        "detail": "Weak color grade",
        "fix": "Apply dark + gold cinematic grade"
    }
    compliance_fail += 1

# ---- §50 Source Cards ----
has_source_cards = any(
    "source" in str(s.get("graphic_description", "")).lower() or
    s.get("graphic_type") == "bar_chart"
    for s in shotlist
)
if has_source_cards:
    compliance["§50_source_cards"] = {
        "status": "PASS",
        "detail": "Source cards present (charts/labels)",
        "fix": None
    }
    compliance_pass += 1
else:
    compliance["§50_source_cards"] = {
        "status": "FAIL",
        "detail": "No source cards detected",
        "fix": "Add source citation overlays"
    }
    compliance_fail += 1

# ---- §53 Title/Thumbnail Promise Match ----
if not thumbnail_files:
    compliance["§53_title_thumb"] = {
        "status": "WARN",
        "detail": "No generated thumbnail image; title/thumbnail assessment is advisory",
        "fix": "Generate a thumbnail when available"
    }
    compliance_warn += 1
elif pass4 and pass4.get("title_thumb_match") is True:
    compliance["§53_title_thumb"] = {
        "status": "PASS",
        "detail": "AI confirmed title matches thumbnail",
        "fix": None
    }
    compliance_pass += 1
elif pass4 and pass4.get("title_thumb_match") is False:
    compliance["§53_title_thumb"] = {
        "status": "FAIL",
        "detail": "Title and thumbnail promise misaligned",
        "fix": "Align title topic with thumbnail"
    }
    compliance_fail += 1
else:
    thumb_text = str(thumbnail_concept.get("text_overlay", "")).lower()
    title_text = " ".join(titles).lower()
    shared = any(w in title_text for w in thumb_text.split() if len(w) > 3)
    if shared:
        compliance["§53_title_thumb"] = {
            "status": "PASS",
            "detail": "Title and thumbnail share keywords",
            "fix": None
        }
        compliance_pass += 1
    else:
        compliance["§53_title_thumb"] = {
            "status": "WARN",
            "detail": "Title/thumbnail theme unclear",
            "fix": "Verify promise alignment"
        }
        compliance_warn += 1

# ---- §55 Subtle CTA ----
cta_words = ["subscribe", "like", "support"]
cta_count = sum(1 for w in cta_words if w in transcript_lower)
if cta_count >= 2:
    compliance["§55_cta"] = {
        "status": "PASS",
        "detail": f"{cta_count}/3 CTA words present",
        "fix": None
    }
    compliance_pass += 1
elif cta_count >= 1:
    compliance["§55_cta"] = {
        "status": "WARN",
        "detail": f"Only {cta_count}/3 CTA words",
        "fix": "Add missing CTA elements"
    }
    compliance_warn += 1
else:
    compliance["§55_cta"] = {
        "status": "FAIL",
        "detail": "No CTA in script",
        "fix": "Add Like, Subscribe, Support"
    }
    compliance_fail += 1

# ---- Display compliance table ----
print("  ┌" + "─" * (TW - 4) + "┐")
print("  │ " + "RULE".ljust(22) + " │ STATUS │ DETAIL".ljust(45) + "│")
print("  ├" + "─" * (TW - 4) + "┤")

def status_sym(s):
    return {"PASS": "✅", "WARN": "⚠️ ", "FAIL": "❌"}.get(s, "?")

for rule, data in compliance.items():
    sym = status_sym(data["status"])
    detail = data["detail"][:42] + "…" if len(data["detail"]) > 42 else data["detail"]
    print(f"  │ {rule[:20].ljust(20)} │ {sym} {data['status']:<4} │ {detail.ljust(43)}│")

print("  └" + "─" * (TW - 4) + "┘")
print()

total_rules = len(compliance)
compliance_score = (
    (compliance_pass * 100 + compliance_warn * 50) / (total_rules * 100)
) * 100
compliance_score = max(0, min(100, compliance_score))

print(f"  📊 Compliance: {compliance_pass} PASS · {compliance_warn} WARN · {compliance_fail} FAIL")
print(f"  🎯 COMPLIANCE SCORE: {compliance_score:.0f}/100")
print(f"     {bar(compliance_score)}")
print()

if compliance_fail > 0:
    print("  🔴 FAILED RULES (must fix before publish):")
    for rule, data in compliance.items():
        if data["status"] == "FAIL":
            print(f"     • {rule}: {data['detail']}")
            if data["fix"]:
                print(f"       → Fix: {data['fix']}")
    print()

if compliance_warn > 0:
    print("  🟡 WARNINGS (recommended fixes):")
    for rule, data in compliance.items():
        if data["status"] == "WARN":
            print(f"     • {rule}: {data['detail']}")
    print()


# ============================================================================
# LAYER 8: AGGREGATE SCORES
# ============================================================================
section("LAYER 8  ·  AGGREGATE SCORES")

# AI scores (converted to 100 scale)
ai_hook_s = ((pass1 or {}).get("hook_score", 7)) * 10
ai_struct_s = ((pass2 or {}).get("structure_score", 7)) * 10
ai_visual_s = ((pass3 or {}).get("visual_score", 7)) * 10
ai_seo_s = ((pass4 or {}).get("seo_score", 7)) * 10

# Weighted overall score (includes compliance)
weights = {
    "technical": 0.13,
    "audio": 0.15,
    "visual_local": 0.13,
    "structure_local": 0.13,
    "content": 0.15,
    "compliance": 0.11,
    "ai_hook": 0.08,
    "ai_structure": 0.04,
    "ai_visual": 0.04,
    "ai_seo": 0.04,
}

overall = (
    tech_score * weights["technical"] +
    audio_score * weights["audio"] +
    visual_score * weights["visual_local"] +
    struct_score * weights["structure_local"] +
    content_score * weights["content"] +
    compliance_score * weights["compliance"] +
    ai_hook_s * weights["ai_hook"] +
    ai_struct_s * weights["ai_structure"] +
    ai_visual_s * weights["ai_visual"] +
    ai_seo_s * weights["ai_seo"]
)

# Grade
if overall >= 92: grade = "A+ (Exceptional)"
elif overall >= 87: grade = "A (Excellent)"
elif overall >= 82: grade = "A- (Very Good)"
elif overall >= 77: grade = "B+ (Good)"
elif overall >= 72: grade = "B (Above Average)"
elif overall >= 65: grade = "C+ (Acceptable)"
elif overall >= 55: grade = "C (Below Standard)"
else: grade = "D (Needs Major Work)"

print(f"  📊 DETAILED SCORE BREAKDOWN")
print()
print(f"  Layer                              Score    Bar")
print(f"  " + "─" * 68)
print(f"  Technical (metadata, streams)      {tech_score:>3}/100  {bar(tech_score, width=35)}")
print(f"  Audio (LUFS, peak, dynamics)       {audio_score:>3}/100  {bar(audio_score, width=35)}")
print(f"  Visual (local frame analysis)      {visual_score:>3}/100  {bar(visual_score, width=35)}")
print(f"  Structure (shots, sections)        {struct_score:>3}/100  {bar(struct_score, width=35)}")
print(f"  Content (script, tags, desc)       {content_score:>3}/100  {bar(content_score, width=35)}")
print(f"  Compliance (System 16.0 rules)     {compliance_score:>3.0f}/100  {bar(compliance_score, width=35)}")
print(f"  " + "─" * 68)
print(f"  AI - Hook Analysis                 {ai_hook_s:>3.0f}/100  {bar(ai_hook_s, width=35)}")
print(f"  AI - Structure Analysis            {ai_struct_s:>3.0f}/100  {bar(ai_struct_s, width=35)}")
print(f"  AI - Visual Analysis               {ai_visual_s:>3.0f}/100  {bar(ai_visual_s, width=35)}")
print(f"  AI - SEO Analysis                  {ai_seo_s:>3.0f}/100  {bar(ai_seo_s, width=35)}")
print(f"  " + "─" * 68)
print()
print(f"  ╔═══════════════════════════════════════════════════════════════╗")
print(f"  ║  OVERALL SCORE: {overall:>5.1f}/100                                    ║")
print(f"  ║  GRADE:         {grade:<45}  ║")
print(f"  ╚═══════════════════════════════════════════════════════════════╝")
print()


# ============================================================================
# LAYER 9: FINAL VERDICT
# ============================================================================
header("LAYER 9  ·  FINAL DIRECTOR VERDICT")

if pass5:
    readiness = pass5.get("readiness_verdict", "UNKNOWN")
    success = pass5.get("success_verdict", "UNKNOWN")
    confidence = pass5.get("confidence_percent", 0)

    # Override verdict if compliance fails
    if compliance_fail > 0:
        readiness = "FIX COMPLIANCE FIRST"
        status_icon = "❌"
        status_msg = "❌ FIX COMPLIANCE FIRST"
    elif readiness == "PUBLISH_NOW":
        status_icon = "✅"
        status_msg = "✅ PUBLISH NOW"
    elif readiness == "FIX_THEN_PUBLISH":
        status_icon = "⚠️ "
        status_msg = "⚠️  FIX HIGH-PRIORITY, THEN PUBLISH"
    else:
        status_icon = "❌"
        status_msg = "❌ MAJOR REVISION NEEDED"

    print(f"  {status_icon}  READINESS  : {status_msg}")
    print(f"  🎯 SUCCESS     : {success}  (confidence: {confidence}%)")
    print()

    print(f"  📊 PERFORMANCE FORECAST (First 30 Days)")
    print(f"  " + "─" * 68)
    views_low = pass5.get("expected_views_30d_low", 0)
    views_high = pass5.get("expected_views_30d_high", 0)
    print(f"     👁️  Expected Views        : {views_low:,} → {views_high:,}")
    print(f"     🖱️  Expected CTR          : {pass5.get('expected_ctr_percent', '?')}%")
    print(f"     ⏱️  Avg View Duration     : {pass5.get('expected_avg_view_duration_percent', '?')}%")
    print(f"     💰 Revenue Estimate      : ${pass5.get('monetization_estimate_usd_30d_low', 0):,} → ${pass5.get('monetization_estimate_usd_30d_high', 0):,}")
    print()

    print(f"  📈 GROWTH TRAJECTORY (6-month outlook)")
    trajectory = pass5.get("growth_trajectory", "N/A")
    wrap_text(trajectory, indent="     ")
    print()

    print(f"  💪 TOP STRENGTHS")
    for s in pass5.get("top_3_strengths", []):
        print(f"     ✅ {s}")
    print()

    print(f"  ⚠️  TOP RISKS")
    for r in pass5.get("top_3_risks", []):
        print(f"     • {r}")
    print()

    print(f"  💬 SENIOR DIRECTOR'S NOTE")
    print(f"  " + "─" * 68)
    note = pass5.get("final_director_note", "")
    wrap_text(note, indent="     ")
    print()


# ============================================================================
# LAYER 10: PRIORITIZED ACTION LIST
# ============================================================================
section("LAYER 10  ·  PRIORITIZED ACTION LIST")

# Collect all issues
all_actions = []

# Compliance FAIL = CRITICAL
for rule, data in compliance.items():
    if data["status"] == "FAIL" and data["fix"]:
        all_actions.append(("CRITICAL", f"[§16 {rule}] {data['fix']}"))

# Compliance WARN = HIGH
for rule, data in compliance.items():
    if data["status"] == "WARN":
        all_actions.append(("HIGH", f"[§16 {rule}] {data['detail']}"))

# Hook improvements
if pass1 and pass1.get("improvements"):
    for i in pass1["improvements"]:
        all_actions.append(("HIGH", f"[HOOK] {i}"))

# Structure fixes
if pass2 and pass2.get("recommended_fixes"):
    for i in pass2["recommended_fixes"]:
        all_actions.append(("HIGH", f"[STRUCTURE] {i}"))

# Visual improvements
if pass3 and pass3.get("improvements"):
    for i in pass3["improvements"]:
        all_actions.append(("MEDIUM", f"[VISUAL] {i}"))

# SEO improvements
if pass4 and pass4.get("improvements"):
    for i in pass4["improvements"]:
        all_actions.append(("MEDIUM", f"[SEO] {i}"))

# Local analysis issues
for issue in tech_issues:
    all_actions.append(("HIGH", f"[TECH] {issue}"))

for issue in audio_issues:
    all_actions.append(("HIGH", f"[AUDIO] {issue}"))

for issue in visual_issues:
    all_actions.append(("MEDIUM", f"[VISUAL] {issue}"))

for issue in struct_issues:
    all_actions.append(("HIGH", f"[STRUCT] {issue}"))

for issue in content_issues:
    all_actions.append(("MEDIUM", f"[CONTENT] {issue}"))

# Split by priority
critical_actions = [a[1] for a in all_actions if a[0] == "CRITICAL"]
high_actions = [a[1] for a in all_actions if a[0] == "HIGH"]
med_actions = [a[1] for a in all_actions if a[0] == "MEDIUM"]

if critical_actions:
    print(f"  🚨 CRITICAL (System 16.0 failures — must fix before publish)")
    print(f"  " + "─" * 68)
    for i, a in enumerate(critical_actions[:10], 1):
        print(f"     {i}. {a}")
    print()

if high_actions:
    print(f"  🔴 HIGH PRIORITY (fix BEFORE publishing)")
    print(f"  " + "─" * 68)
    for i, a in enumerate(high_actions[:8], 1):
        print(f"     {i}. {a}")
    print()

if med_actions:
    print(f"  🟡 MEDIUM PRIORITY (fix if possible)")
    print(f"  " + "─" * 68)
    for i, a in enumerate(med_actions[:8], 1):
        print(f"     {i}. {a}")
    print()

if not critical_actions and not high_actions and not med_actions:
    print(f"  ✅ NO CRITICAL ACTIONS")
    print(f"     Video is production-ready. Publish with confidence.")
    print()


# ============================================================================
# SAVE FULL REPORT TO JSON
# ============================================================================
report_data = {
    "metadata": {
        "reviewed_at": datetime.now().isoformat(),
        "video_file": str(VIDEO_FILE),
        "video_name": VIDEO_FILE.name,
        "analysis_source": ANALYSIS_SRC.name,
        "duration_min": round(duration_s / 60, 2),
        "duration_s": duration_s,
        "review_version": "v3.0 (System 16.0 Compliant)",
    },
    "scores": {
        "technical": tech_score,
        "audio": audio_score,
        "visual_local": visual_score,
        "structure_local": struct_score,
        "content": content_score,
        "compliance": round(compliance_score, 1),
        "ai_hook": round(ai_hook_s, 1),
        "ai_structure": round(ai_struct_s, 1),
        "ai_visual": round(ai_visual_s, 1),
        "ai_seo": round(ai_seo_s, 1),
        "overall": round(overall, 2),
        "grade": grade,
    },
    "compliance_audit": compliance,
    "compliance_summary": {
        "pass": compliance_pass,
        "warn": compliance_warn,
        "fail": compliance_fail,
        "score": round(compliance_score, 1),
    },
    "technical_report": tech,
    "audio_report": audio_report,
    "visual_report": visual_report,
    "structure_report": struct,
    "content_report": content,
    "ai_pass1_hook": pass1,
    "ai_pass2_structure": pass2,
    "ai_pass3_visual": pass3,
    "ai_pass4_seo": pass4,
    "ai_pass5_prediction": pass5,
    "actions": {
        "critical": critical_actions,
        "high_priority": high_actions,
        "medium_priority": med_actions,
    },
    "issues_by_layer": {
        "technical": tech_issues,
        "audio": audio_issues,
        "visual": visual_issues,
        "structure": struct_issues,
        "content": content_issues,
    },
}

report_file = output_dir / "director_review_full.json"
with open(report_file, "w", encoding="utf-8") as f:
    json.dump(report_data, f, indent=2, ensure_ascii=False)


# ============================================================================
# FINAL SUMMARY
# ============================================================================
header("REVIEW COMPLETE")

print(f"  ⏱️  Total review time: {datetime.now().strftime('%H:%M:%S')}")
print(f"  📄 Full report saved: {report_file.name}")
print(f"  📁 Location: {report_file}")
print()
print(f"  ╔═══════════════════════════════════════════════════════════════╗")
print(f"  ║                       FINAL SUMMARY                            ║")
print(f"  ╠═══════════════════════════════════════════════════════════════╣")
print(f"  ║  🎬 Duration      : {duration_s/60:>6.2f} minutes                         ║")
print(f"  ║  📊 Overall Score : {overall:>6.1f} / 100                          ║")
print(f"  ║  🎓 Grade         : {grade:<40}  ║")
print(f"  ╠═══════════════════════════════════════════════════════════════╣")
print(f"  ║  🛡️  Compliance    : {compliance_pass} PASS / {compliance_warn} WARN / {compliance_fail} FAIL".ljust(66) + "║")
print(f"  ╠═══════════════════════════════════════════════════════════════╣")

if pass5:
    verdict = pass5.get("readiness_verdict", "?")
    if compliance_fail > 0:
        verdict = "FIX_COMPLIANCE_FIRST"
    success = pass5.get("success_verdict", "?")
    print(f"  ║  📋 Readiness     : {verdict:<40}  ║")
    print(f"  ║  🎯 Success       : {success:<40}  ║")

print(f"  ╠═══════════════════════════════════════════════════════════════╣")

if compliance_fail > 0:
    recommendation = "❌ FIX COMPLIANCE FIRST"
elif overall >= 82:
    recommendation = "✅ PUBLISH NOW"
elif overall >= 72:
    recommendation = "⚠️  FIX HIGH-PRIORITY, THEN PUBLISH"
else:
    recommendation = "❌ MAJOR REVISION NEEDED"

print(f"  ║  🎬 RECOMMENDATION: {recommendation:<40}  ║")
print(f"  ╚═══════════════════════════════════════════════════════════════╝")
print()

if compliance_fail > 0:
    print(f"  🚨 {compliance_fail} SYSTEM 16.0 FAILURE(S) — must fix before publish.")
    print(f"     See director_review_full.json 'compliance_audit' for details.")
elif high_actions:
    print(f"  ⚠️  {len(high_actions)} HIGH-PRIORITY actions recommended before publish.")
elif overall >= 82:
    print(f"  ✅ Ready to publish. Upload to YouTube!")
print()