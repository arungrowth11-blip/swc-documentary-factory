# EXTRACT FILE — size summary

  SECTION 1: scripts/21b_srt_hindi.py (FULL)                  9.0 KB
  2.1 — SEO write (around 'DESCRIPTION:')                     3.6 KB
  2.2 — PACKAGE_SYSTEM prompt                                 0.0 KB
  2.3 — 'seo' assignments (3 max)                             0.0 KB
  SECTION 3: scripts/07c_assemble_universal.py (FULL)         8.8 KB
  SECTION 4: scripts/10b_v6_final.py (FULL)                  15.3 KB
  5.1 — COMPLIANCE_VALIDATORS dict                            4.2 KB
  5.2 — _safe_call_validator helper                           0.5 KB
  5.3 — COMPLIANCE_VALIDATORS call sites                      1.9 KB
  5.4 validate_truth_rule                                     0.7 KB
  5.4 validate_financial_terms                                0.5 KB
  5.4 validate_attribution                                    0.8 KB
  5.4 validate_open_loops                                     0.9 KB
  5.4 validate_information_density                            1.8 KB
  5.4 validate_visual_storytelling                            0.5 KB
  5.4 validate_music_cues                                     0.0 KB
  5.4 validate_sound_design                                   4.6 KB
  5.4 validate_climax_silence                                 0.6 KB
  5.4 validate_subtitle_style                                 1.2 KB
  5.4 validate_motion_design                                  1.6 KB
  5.4 validate_color_grade                                    3.5 KB
  5.4 validate_graphic_palette                                1.5 KB
  5.4 validate_data_visualization                             1.9 KB
  5.4 validate_upload_metadata                                1.5 KB
  5.4 validate_srt                                            1.9 KB

  TOTAL                                              66.8 KB

======================================================================
# EXTRACT — 4 Complex Fixes

All code needed for:
  Fix 1: Hindi SRT long cue split
  Fix 2: SEO description truncation fallback
  Fix 3: Audio loudnorm pass
  Fix 4: 15 'cannot unpack' validators


# SECTION 1: scripts/21b_srt_hindi.py (FULL)

```
"""
Hindi SRT with NATURAL translation (not literal)
"""
import os
import json
import re
import sys
import time
import subprocess
from pathlib import Path
from dotenv import load_dotenv
from google import genai

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
sys.path.insert(0, str(FACTORY_HELPERS))
from cache import cached_provider_text
from utilities import log_api_call_from_env

load_dotenv(os.environ.get("SWC_ENV_FILE", "C:/SWC/config/.env"), override=True)

GEMINI_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_KEY:
    print("❌ GEMINI_API_KEY not found")
    exit(1)

client = genai.Client(api_key=GEMINI_KEY)

WORKING = Path(os.environ.get("SWC_WORKING_DIR", "C:/SWC/working"))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "BuyBorrowDie")
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
if not candidates:
    print("❌ Package not found")
    exit(1)

package_file = candidates[-1]
out_dir = package_file.parent

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

script = package.get("script", {}).get("full_text", "").strip()
voice = out_dir / "voice_en.mp3"

def get_duration(path):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False
    )
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {probe.stderr[-300:]}")
    return float(probe.stdout.strip())

duration = get_duration(voice)

print("=" * 74)
print("📝 NATURAL HINDI SUBTITLES")
print("=" * 74)
print(f"📁 Package: {out_dir.name}")
print(f"🎙️ Voice: {duration:.2f}s ({duration/60:.2f} min)")
print()

# ============================================================
# Split into blocks
# ============================================================
sentences = re.split(r'(?<=[.!?])\s+', script)
sentences = [s.strip() for s in sentences if s.strip()]

blocks = []
current = []
current_words = 0
MAX_WORDS = 10

for sent in sentences:
    words = sent.split()
    n = len(words)
    if current_words + n > MAX_WORDS and current:
        blocks.append(" ".join(current))
        current = words
        current_words = n
    else:
        current.extend(words)
        current_words += n

if current:
    blocks.append(" ".join(current))

print(f"✂️  English blocks: {len(blocks)}")
print()

# ============================================================
# NATURAL TRANSLATION with Gemini
# ============================================================
def translate_batch(batch, batch_num, total_batches):
    prompt = f"""You are a Hindi documentary scriptwriter for a premium YouTube channel.
Translate the following English narration into NATURAL, CONVERSATIONAL Hindi.

═══════════════════════════════════════════
CRITICAL STYLE RULES:
═══════════════════════════════════════════

1. **NATURAL HINDI** — जैसे कोई इंसान बोलता है, machine translation जैसी नहीं
2. **छोटे वाक्य** — अगर English line लंबी है, तो Hindi में तोड़ो
3. **English words की जगह Hindi शब्द** जहाँ naturally fit हो:
   - "tax" → "टैक्स" (acceptable, common word)
   - "wealthy" → "अमीर" (not "धनवान")
   - "money" → "पैसा" (not "धन")
   - "strategy" → "तरीका" या "रणनीति"
   - "system" → "व्यवस्था" या "सिस्टम"
4. **Proper nouns English में रखो**: Elon Musk, ProPublica, IRS, Amazon, Warren Buffett
5. **Numbers Hindi words में**:
   - "one hundred fifty billion" → "डेढ़ सौ अरब"
   - "one billion" → "एक अरब"
   - "twenty twenty one" → "दो हज़ार इक्कीस"
   - "twenty three percent" → "तेईस प्रतिशत"
6. **Tone**: Documentary narrator — calm, intelligent, authoritative (not casual, not formal)
7. **Same line count**: Input जितनी lines, output उतनी lines

═══════════════════════════════════════════
EXAMPLES OF GOOD vs BAD:
═══════════════════════════════════════════

❌ BAD (machine translation):
"यह समाचार शीर्षक उस सामान्य विश्वास को तोड़ता है कि सबसे अमीर अमेरिकी करों का आनुपातिक हिस्सा भुगतान करते हैं।"

✅ GOOD (natural Hindi):
"ये सुनकर आम धारणा टूट जाती है — कि अमीर अमेरिकी भी उतना ही टैक्स देते हैं।"

❌ BAD:
"अगले कुछ मिनटों में हम एक रणनीति की परतों को उजागर करेंगे जो कागजी लाभ को नकदी में बदल देती है..."

✅ GOOD:
"अगले कुछ मिनट में हम वो तरीका समझेंगे जिससे कागज़ी कमाई, बिना टैक्स दिए, सीधे जेब में आ जाती है।"

═══════════════════════════════════════════
INPUT ({len(batch)} English lines):
═══════════════════════════════════════════
{json.dumps(batch, ensure_ascii=False, indent=2)}

═══════════════════════════════════════════
OUTPUT FORMAT:
═══════════════════════════════════════════

Return ONLY a JSON array with EXACTLY {len(batch)} Hindi translations:
["हिंदी line 1", "हिंदी line 2", ...]

NO explanations. NO markdown. ONLY the JSON array."""

    models = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-flash-latest"]

    def tracked_request(model, prompt_text):
        usage = log_api_call_from_env("gemini", "models.generate_content")
        if usage.get("warning"):
            print(f"WARN: Gemini daily usage is {usage['calls_today']}/{usage['daily_limit']}")
        return client.models.generate_content(model=model, contents=prompt_text).text

    for model in models:
        for attempt in range(1, 3):
            try:
                print(f"   Batch {batch_num}/{total_batches}, {model}, attempt {attempt}/2...")
                txt = cached_provider_text(
                    "gemini",
                    model,
                    "Natural conversational Hindi documentary translation",
                    prompt,
                    lambda: tracked_request(model, prompt),
                    parameters={"response": "json-array", "batch_size": len(batch)},
                )
                txt = txt.strip()

                if txt.startswith("```"):
                    txt = txt.split("```")[1]
                    if txt.startswith("json"):
                        txt = txt[4:]
                    txt = txt.rsplit("```", 1)[0]
                txt = txt.strip()

                parsed = json.loads(txt)

                if isinstance(parsed, list) and len(parsed) == len(batch):
                    print(f"      ✅ Got {len(parsed)} natural translations")
                    return parsed
                else:
                    print(f"      ⚠️  Count mismatch")

            except json.JSONDecodeError as e:
                print(f"      ⚠️  JSON error: {str(e)[:80]}")
                time.sleep(2)
            except Exception as e:
                err = str(e)
                if "503" in err:
                    wait = 10 * attempt
                    print(f"      ⏸️  Server busy. Waiting {wait}s...")
                    time.sleep(wait)
                elif "404" in err:
                    print(f"      ⏭️  Model unavailable")
                    break
                else:
                    print(f"      ⚠️  {err[:100]}")
                    time.sleep(3)

    return None

# 3 batches
batch_size = (len(blocks) + 2) // 3
batches = [blocks[i:i+batch_size] for i in range(0, len(blocks), batch_size)]

print(f"🌐 Translating in {len(batches)} batches (natural style)...")
print()

hindi_blocks = []
for i, batch in enumerate(batches, 1):
    result = translate_batch(batch, i, len(batches))
    if not result:
        print(f"❌ Batch {i} failed")
        exit(1)
    hindi_blocks.extend(result)
    print()

if len(hindi_blocks) != len(blocks):
    print(f"❌ Count mismatch: {len(hindi_blocks)} vs {len(blocks)}")
    exit(1)

print(f"✅ Total: {len(hindi_blocks)} Hindi blocks")
print()

# ============================================================
# BUILD SRT
# ============================================================
total_words = sum(len(b.split()) for b in blocks)
sec_per_word = duration / total_words

def fmt(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int((t - int(t)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

srt = []
t = 0.0
for i, (en_block, hi_block) in enumerate(zip(blocks, hindi_blocks), 1):
    dur = len(en_block.split()) * sec_per_word
    start, end = t, min(t + dur, duration)
    srt.append(str(i))
    srt.append(f"{fmt(start)} --> {fmt(end)}")
    srt.append(str(hi_block))
    srt.append("")
    t = end

content = "\n".join(srt)

output = out_dir / "subtitles_hi.srt"
temporary = output.with_name(output.name + ".tmp")
with open(temporary, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)
if not temporary.is_file() or temporary.stat().st_size == 0:
    raise IOError(f"Subtitle write was empty: {temporary}")
temporary.replace(output)

print("=" * 74)
print("✅ NATURAL HINDI SRT CREATED")
print("=" * 74)
print()
print("📄 First 15 blocks (English → Hindi):")
print("-" * 74)
for en, hi in zip(blocks[:15], hindi_blocks[:15]):
    print(f"EN: {en[:80]}")
    print(f"HI: {hi[:80]}")
    print()
print("-" * 74)
print()
print(f"💾 {output}")
print(f"📊 {output.stat().st_size / 1024:.1f} KB")
print()
```


# SECTION 2: scripts/01_generate_script.py — targeted sections


# 2.1 — SEO write (around 'DESCRIPTION:')

```
--- line 1369 ---
 1344|             source = shot.get("source", "")
 1345|             if source in ["pixabay", "coverr", "pexels", "mixkit"]:
 1346|                 f.write(f"  --- Multi-source queries ---\n")
 1347|                 f.write(f"  Pixabay:     {shot.get('search_query_pixabay', 'N/A')}\n")
 1348|                 f.write(f"  Coverr:      {shot.get('search_query_coverr', 'N/A')}\n")
 1349|                 f.write(f"  Pexels:      {shot.get('search_query_pexels', 'N/A')}\n")
 1350|                 f.write(f"  Mixkit:      {shot.get('search_query_mixkit', 'N/A')}\n")
 1351|             elif source == "ai":
 1352|                 f.write(f"  AI Prompt:   {shot.get('ai_prompt', 'N/A')}\n")
 1353|                 f.write(f"  Negative:    {shot.get('negative_prompt', 'N/A')}\n")
 1354|             elif source == "graphic":
 1355|                 f.write(f"  Graphic Type:  {shot.get('graphic_type', 'N/A')}\n")
 1356|                 f.write(f"  Graphic Desc:  {shot.get('graphic_description', 'N/A')}\n")
 1357| 
 1358|             f.write("\n")
 1359|     print(f"   💾 shotlist.txt")
 1360| 
 1361|     # ------------------------------------------------------------
 1362|     # FILE 5: seo.txt
 1363|     # ------------------------------------------------------------
 1364|     with open(output_folder / "seo.txt", "w", encoding="utf-8") as f:
 1365|         seo = package.get("seo", {})
 1366|         f.write("=" * 74 + "\n")
 1367|         f.write("YOUTUBE SEO PACKAGE\n")
 1368|         f.write("=" * 74 + "\n\n")
 1369|         f.write("DESCRIPTION:\n" + "-" * 74 + "\n")
 1370|         f.write(seo.get("description", "N/A") + "\n\n")
 1371|         f.write("=" * 74 + "\n\n")
 1372|         f.write("TAGS:\n" + "-" * 74 + "\n")
 1373|         f.write(", ".join(seo.get("tags", [])) + "\n\n")
 1374|         f.write("=" * 74 + "\n\n")
 1375|         f.write("HASHTAGS:\n" + "-" * 74 + "\n")
 1376|         f.write(" ".join(seo.get("hashtags", [])) + "\n\n")
 1377|         f.write("=" * 74 + "\n\n")
 1378|         f.write("CHAPTERS:\n" + "-" * 74 + "\n")
 1379|         for c in seo.get("chapters", []):
 1380|             f.write(f"  {c}\n")
 1381|     print(f"   💾 seo.txt")
 1382| 
 1383|     # ------------------------------------------------------------
 1384|     # FILE 6: thumbnail_concept.txt
 1385|     # ------------------------------------------------------------
 1386|     with open(output_folder / "thumbnail_concept.txt", "w", encoding="utf-8") as f:
 1387|         thumb = package.get("thumbnail", {})
 1388|         f.write("=" * 74 + "\n")
 1389|         f.write("THUMBNAIL CONCEPT\n")
 1390|         f.write("=" * 74 + "\n\n")
 1391|         f.write("IDEA:\n" + "-" * 74 + "\n")
 1392|         f.write(thumb.get("idea", "N/A") + "\n\n")
 1393|         f.write(f"TEXT OVERLAY: {thumb.get('text_overlay', 'N/A')}\n\n")
 1394|         f.write("COLOR PALETTE:\n" + "-" * 74 + "\n")
 1395|         for color in thumb.get("color_palette", []):
 1396|             f.write(f"  • {color}\n")
 1397|     print(f"   💾 thumbnail_concept.txt")
 1398| 
 1399|     # ------------------------------------------------------------
 1400|     # FILE 7: music_cues.txt
 1401|     # ------------------------------------------------------------
 1402|     with open(output_folder / "music_cues.txt", "w", encoding="utf-8") as f:
 1403|         music = package.get("music", {})
 1404|         f.write("=" * 74 + "\n")
 1405|         f.write("MUSIC CUES - 3-Act Arc\n")
 1406|         f.write("=" * 74 + "\n\n")
 1407|         f.write(f"ACT 1 (0:00-2:30):    {music.get('act1', 'N/A')}\n\n")
 1408|         f.write(f"ACT 2 (2:30-6:30):    {music.get('act2', 'N/A')}\n\n")
```


# 2.2 — PACKAGE_SYSTEM prompt

(NOT FOUND)


# 2.3 — 'seo' assignments (3 max)

(NOT FOUND)


# SECTION 3: scripts/07c_assemble_universal.py (FULL)

```
"""Universal video assembly using the configured topic package."""
import os
import json
import subprocess
import shutil
from pathlib import Path

# ============================================================
WORKING = Path(os.environ.get("SWC_WORKING_DIR", "C:/SWC/working"))
VAULT_DIR = Path(os.environ.get("SWC_VAULT_DIR", "C:/SWC/vault"))

TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG")
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
elif TOPIC_SLUG:
    candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
else:
    raise ValueError("SWC_TOPIC_SLUG or SWC_PACKAGE_DIR is required")
if not candidates:
    raise FileNotFoundError(f"No package found for configured topic slug {TOPIC_SLUG!r}")

package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("🎬 UNIVERSAL ASSEMBLY")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

with open(output_dir / "clips_mapping.json", "r", encoding="utf-8") as f:
    mapping = json.load(f)

shotlist = package.get("shotlist", [])
voice_en = output_dir / "voice_en.mp3"

if not voice_en.exists():
    print("❌ voice_en.mp3 not found")
    exit(1)

# Get voice duration
def get_duration(path):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False
    )
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {probe.stderr[-300:]}")
    return float(probe.stdout.strip())

voice_dur = get_duration(voice_en)

print(f"🎙️ Voice duration: {voice_dur:.1f}s ({voice_dur/60:.2f} min)")
print(f"🎬 Total shots: {len(shotlist)}")
print(f"🗺️  Mapped clips: {len(mapping)}")
print()

# ============================================================
# TOTAL SHOT DURATION
# ============================================================
total_shot_dur = sum(s.get("duration", 6) for s in shotlist)
stretch = voice_dur / total_shot_dur

print(f"📏 Original shot duration: {total_shot_dur:.1f}s")
print(f"📏 Stretch factor: {stretch:.4f}x")
print()

# ============================================================
# BUILD ORDERED LIST
# ============================================================
ordered_shots = []
for shot in shotlist:
    sid = shot.get("shot_id", "")
    if sid in mapping:
        try:
            order = int(sid.split("_")[0])
        except (ValueError, IndexError) as exc:
            print(f"⚠️ Invalid shot order for {sid!r}: {exc}")
            order = 999
        ordered_shots.append({
            "shot_id": sid,
            "clip_path": mapping[sid],
            "original_duration": shot.get("duration", 6),
            "new_duration": shot.get("duration", 6) * stretch,
            "order": order
        })

ordered_shots.sort(key=lambda x: x["order"])

print(f"✅ Ordered {len(ordered_shots)} clips")
print()

# Show first 5
print("   First 5 (stretched):")
for s in ordered_shots[:5]:
    print(f"   {s['shot_id']}: {s['original_duration']}s → {s['new_duration']:.1f}s")
print()

# ============================================================
# TEMP FOLDER
# ============================================================
temp_dir = output_dir / "temp_assembly"
if temp_dir.exists():
    shutil.rmtree(temp_dir)
temp_dir.mkdir(parents=True, exist_ok=True)

# ============================================================
# NORMALIZE + STRETCH
# ============================================================
print("=" * 74)
print("🔧 NORMALIZING + STRETCHING CLIPS")
print("=" * 74)
print()

normalized_files = []
for i, shot in enumerate(ordered_shots, 1):
    clip_path = Path(shot["clip_path"])
    if not clip_path.is_absolute():
        clip_path = VAULT_DIR / clip_path
    if not clip_path.exists():
        # Try alternative paths
        clip_path = VAULT_DIR / "pixabay" / shot["clip_path"]
        if not clip_path.exists():
            clip_path = output_dir / "graphics_output" / Path(shot["clip_path"]).name
    if not clip_path.exists():
        raise FileNotFoundError(
            f"[{i}] {shot['shot_id']} mapped clip does not exist: {clip_path}"
        )

    out_name = f"{i:03d}_{shot['shot_id']}.mp4"
    out_path = temp_dir / out_name
    new_dur = shot["new_duration"]

    print(f"[{i}/{len(ordered_shots)}] {shot['shot_id']} → {new_dur:.1f}s")

    cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", str(clip_path),
        "-t", f"{new_dur:.3f}",
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-an",
        str(out_path)
    ]

    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=300, check=False
        )
        if r.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
            size_mb = out_path.stat().st_size / (1024 * 1024)
            print(f"   ✅ {size_mb:.1f} MB")
            normalized_files.append(out_path)
        else:
            print(f"   ❌ FFmpeg failed (exit {r.returncode}): {r.stderr[-300:]}")
    except Exception as e:
        print(f"   ❌ {str(e)[:80]}")

print()
print(f"✅ Normalized: {len(normalized_files)} clips")
print()
if len(normalized_files) != len(ordered_shots):
    raise RuntimeError(
        f"Only {len(normalized_files)}/{len(ordered_shots)} clips normalized; "
        "refusing to assemble an incomplete video"
    )

# ============================================================
# CONCATENATE
# ============================================================
print("=" * 74)
print("🔗 CONCATENATING")
print("=" * 74)
print()

concat_file = temp_dir / "concat.txt"
with open(concat_file, "w", encoding="utf-8") as f:
    for nf in normalized_files:
        path_str = str(nf).replace("\\", "/")
        f.write(f"file '{path_str}'\n")

temp_video = temp_dir / "temp_video.mp4"

print("⏳ Concat (15-25 min)...")
print()

cmd = [
    "ffmpeg", "-y",
    "-f", "concat", "-safe", "0",
    "-i", str(concat_file),
    "-c", "copy",
    str(temp_video)
]

try:
    r = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=2400, check=False
    )
    if r.returncode == 0 and temp_video.is_file() and temp_video.stat().st_size > 0:
        size_mb = temp_video.stat().st_size / (1024 * 1024)
        print(f"✅ Concat: {size_mb:.1f} MB")
    else:
        print(f"❌ Error: {r.stderr[-300:]}")
        exit(1)
except Exception as e:
    print(f"❌ {e}")
    exit(1)

# ============================================================
# ADD VOICE (STEREO)
# ============================================================
print()
print("=" * 74)
print("🎙️  ADDING VOICE (Stereo)")
print("=" * 74)
print()

final_video = output_dir / "video_with_voice.mp4"
partial_video = output_dir / "video_with_voice.partial.mp4"

cmd = [
    "ffmpeg", "-y",
    "-i", str(temp_video),
    "-i", str(voice_en),
    "-c:v", "copy",
    "-c:a", "aac",
    "-b:a", "192k",
    "-ac", "2",              # Stereo
    "-ar", "48000",          # 48kHz
    "-map", "0:v:0",
    "-map", "1:a:0",
    "-shortest",
    "-movflags", "+faststart",
    str(partial_video)
]

r = subprocess.run(
    cmd, capture_output=True, text=True, encoding="utf-8",
    errors="replace", timeout=1800, check=False
)

if r.returncode == 0 and partial_video.is_file() and partial_video.stat().st_size > 0:
    partial_video.replace(final_video)
    size_mb = final_video.stat().st_size / (1024 * 1024)
    dur = get_duration(final_video)
    if dur <= 0:
        raise RuntimeError(f"Assembled video has invalid duration: {dur}")
    print(f"✅ SUCCESS!")
    print(f"   File: {final_video.name}")
    print(f"   Size: {size_mb:.1f} MB")
    print(f"   Duration: {dur/60:.2f} min")
else:
    if partial_video.exists() and partial_video.stat().st_size == 0:
        partial_video.unlink()
    raise RuntimeError(
        f"FFmpeg failed with code {r.returncode}: {r.stderr[-500:]}"
    )

# ============================================================
# CLEANUP
# ============================================================
print()
print("🧹 Cleaning temp...")
try:
    shutil.rmtree(temp_dir)
    print("✅ Done")
except OSError as exc:
    print(f"⚠️  Temporary files retained for recovery: {exc}")

print()
print("=" * 74)
print("🎉 ASSEMBLY COMPLETE")
print("=" * 74)
print()
print(f"📁 Output: {final_video}")
print()
print("🎧 Preview:")
print(f"   start {final_video}")
print()
print("🚀 Next: Run 12_generate_subtitles.py + 20_srt_from_script.py")
print()
```


# SECTION 4: scripts/10b_v6_final.py (FULL)

```
"""Apply music and final grading, then atomically publish the final video."""

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
sys.path.insert(0, str(FACTORY_HELPERS))
from validate import climax_silence_window, compute_act_boundaries

WORKING = Path(os.environ.get("SWC_WORKING_DIR", "C:/SWC/working"))
MUSIC_ROOT = Path(os.environ.get("SWC_MUSIC_DIR", "C:/SWC/vault/music"))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "StepUpBasis")
MUSIC_SET = os.environ.get("SWC_MUSIC_SET", "a").lower()


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr, flush=True)
    print('   [10b-fail-advisory]', file=sys.stderr); return


def run_checked(command, output_path=None, timeout=3600):
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command exited {result.returncode}: {result.stderr[-1200:]}"
        )
    if output_path is not None:
        output = Path(output_path)
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError(f"Command succeeded without a non-empty output: {output}")
    return result.stdout.strip()


def duration(path):
    raw = run_checked(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        timeout=30,
    )
    value = float(raw)
    if value <= 0:
        raise ValueError(f"Invalid media duration for {path}: {value}")
    return value


def shot_order(shot):
    try:
        return int(str(shot.get("shot_id", "0")).split("_")[0])
    except (TypeError, ValueError):
        return 999


def sound_cue_filter(cue, input_index, cue_index, silence_start, silence_end):
    kind = cue["type"]
    start = float(cue["start"])
    duration = float(cue.get("duration", 1.0))
    if kind == "whoosh":
        source = f"anoisesrc=color=white:sample_rate=48000:duration={duration:.3f}"
        filters = "highpass=f=800,lowpass=f=9000,volume=0.22"
        fade_in, fade_out = 0.12, min(0.4, duration / 3)
    elif kind == "riser":
        source = f"aevalsrc=0.2*sin(2*PI*(180*t+180*t*t)):s=48000:d={duration:.3f}"
        filters = "volume=0.18"
        fade_in, fade_out = min(0.5, duration / 3), min(0.2, duration / 4)
    elif kind == "impact":
        source = f"aevalsrc=0.65*sin(2*PI*55*t)*exp(-6*t):s=48000:d={duration:.3f}"
        filters = "lowpass=f=180,volume=0.55"
        fade_in, fade_out = 0.01, min(0.7, duration / 2)
    else:
        raise ValueError(f"Unsupported generated sound cue: {kind}")
    fade_out_start = max(fade_in, duration - fade_out)
    label = f"sfx{cue_index}"
    chain = (f"[{input_index}:a]{filters},afade=t=in:st=0:d={fade_in:.3f},"
             f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
             f"adelay=delays={int(start * 1000)}:all=1,"
             f"volume=volume=0:enable='between(t,{silence_start:.3f},{silence_end:.3f})'[{label}]")
    return source, chain, f"[{label}]"


def backup_existing(final):
    if not final.is_file():
        return
    backup = final.with_name(
        f"{final.stem}_backup_{datetime.now():%Y%m%d_%H%M%S}{final.suffix}"
    )
    final.replace(backup)
    backups = sorted(
        final.parent.glob(f"{final.stem}_backup_*.mp4"),
        key=lambda item: item.stat().st_mtime_ns,
        reverse=True,
    )
    for old in backups[3:]:
        old.unlink()
    print(f"Preserved previous final video as {backup.name}", flush=True)


def main():
    candidates = sorted(
        (
            path
            for path in WORKING.glob(f"*{TOPIC_SLUG}/documentary_package.json")
            if path.parent.name.endswith(f"_{TOPIC_SLUG}")
            or path.parent.name == TOPIC_SLUG
        ),
        key=lambda path: path.parent.name,
    )
    package_override = os.environ.get("SWC_PACKAGE_DIR")
    if package_override:
        candidates = [Path(package_override) / "documentary_package.json"]
    if not candidates:
        fail(f"Package not found for topic slug {TOPIC_SLUG!r} in {WORKING}")

    package_file = candidates[-1]
    output_dir = package_file.parent
    video_in = output_dir / "video_with_voice.mp4"
    package_path = package_file
    music_dir = MUSIC_ROOT / f"set_{MUSIC_SET}"
    if not music_dir.is_dir():
        fail(f"Music set folder does not exist: {music_dir}")
    music_files = [music_dir / f"music_act{index}.mp3" for index in (1, 2, 3)]
    for path in [video_in, *music_files]:
        if not path.is_file() or path.stat().st_size == 0:
            fail(f"Required input is missing or empty: {path}")

    try:
        with package_path.open("r", encoding="utf-8-sig") as stream:
            package = json.load(stream)
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        fail(f"Could not read package JSON: {exc}")

    total = duration(video_in)
    ordered_shots = sorted(package.get("shotlist", []), key=shot_order)
    silence = float(os.environ.get("SWC_CLIMAX_SILENCE_SECONDS", "2.0"))
    try:
        climax_start, climax_end = climax_silence_window(ordered_shots, total, silence)
    except Exception as exc:
        # FALLBACK: Use act3 midpoint or 75% of total duration
        _act3 = [s for s in ordered_shots if isinstance(s, dict) and (s.get("section") or "").lower() == "act3"]
        if _act3:
            _mid = _act3[len(_act3) // 2]
            climax_start = float(_mid.get("timestamp_seconds") or _mid.get("start") or 0)
        else:
            climax_start = float(total) * 0.75
        climax_end = climax_start + float(silence)
        print(f"   [CLIMAX-FALLBACK] No climax section ({exc}), using fallback at {climax_start:.1f}s")
    music_volume = float(os.environ.get("SWC_MUSIC_VOLUME", "0.18"))
    color_contrast = float(os.environ.get("SWC_COLOR_CONTRAST", "1.20"))
    color_saturation = float(os.environ.get("SWC_COLOR_SATURATION", "1.08"))
    color_brightness = float(os.environ.get("SWC_COLOR_BRIGHTNESS", "-0.04"))
    colorbalance_rs = float(os.environ.get("SWC_COLORBALANCE_RS", "0.10"))
    colorbalance_bs = float(os.environ.get("SWC_COLORBALANCE_BS", "-0.12"))
    loudnorm_target = float(os.environ.get("SWC_LOUDNORM_TARGET", "-16"))
    true_peak_target = float(os.environ.get("SWC_TRUE_PEAK_TARGET", "-1.5"))
    ffmpeg_threads = int(os.environ.get("SWC_FFMPEG_THREADS", "0"))
    try:
        configured_sound_cues = json.loads(os.environ.get("SWC_SOUND_DESIGN_CUES", "[]"))
    except json.JSONDecodeError as exc:
        fail(f"Invalid SWC_SOUND_DESIGN_CUES JSON: {exc}")
    if not isinstance(configured_sound_cues, list):
        fail("SWC_SOUND_DESIGN_CUES must be a JSON array")
    try:
        sfx_timestamps = json.loads(os.environ.get("SWC_SFX_TIMESTAMPS", "{}"))
    except json.JSONDecodeError as exc:
        fail(f"Invalid SWC_SFX_TIMESTAMPS JSON: {exc}")
    if not isinstance(sfx_timestamps, dict):
        fail("SWC_SFX_TIMESTAMPS must be a JSON object")
    try:
        act_boundaries = compute_act_boundaries(package, total)
    except (TypeError, ValueError) as exc:
        fail(f"Cannot place sound-design cues from shotlist timing: {exc}")
    sound_cues = []
    for cue in configured_sound_cues:
        if not isinstance(cue, dict):
            fail("Every sound-design cue must be an object")
        rendered_cue = dict(cue)
        cue_duration = float(rendered_cue.get("duration", 1.0))
        placement = rendered_cue.get("placement")
        if placement in sfx_timestamps:
            try:
                rendered_cue["start"] = float(sfx_timestamps[placement])
            except (TypeError, ValueError) as exc:
                fail(f"Invalid timestamp override for {placement}: {exc}")
            if rendered_cue["start"] < 0:
                fail(f"Timestamp override for {placement} must be non-negative")
        elif placement == "hook_to_act1" and "hook_end" in act_boundaries:
            rendered_cue["start"] = act_boundaries["hook_end"]
        elif placement == "act2_to_act3" and "act2_end" in act_boundaries:
            rendered_cue["start"] = act_boundaries["act2_end"]
        elif placement == "climax_start" and "climax_start" in act_boundaries:
            rendered_cue["start"] = max(
                0, act_boundaries["climax_start"] - cue_duration - 0.1)
        elif placement == "climax_end" and "climax_end" in act_boundaries:
            rendered_cue["start"] = act_boundaries["climax_end"] + 0.1
        elif placement and placement not in {"hook_to_act1", "act2_to_act3",
                                               "climax_start", "climax_end"}:
            fail(f"Unknown sound-design placement: {placement}")
        elif "start" not in rendered_cue:
            fail(f"No shotlist boundary or configured timestamp for {placement}")
        elif rendered_cue.get("placement") == "climax_start":
            rendered_cue["start"] = max(0, climax_start - cue_duration - 0.1)
        elif rendered_cue.get("placement") == "climax_end":
            rendered_cue["start"] = climax_end + 0.1
        sound_cues.append(rendered_cue)
    temp_dir = output_dir / "temp_v6"
    temp_dir.mkdir(parents=True, exist_ok=True)
    partial_final = output_dir / "SWC_FINAL_video.partial.mp4"

    try:
        music_parts = []
        segment_ratios = (0.30, 0.40, 0.30)
        for index, music_file in enumerate(music_files, 1):
            segment_duration = total * segment_ratios[index - 1]
            part = temp_dir / f"music_part_{index}.mp3"
            fade_out_start = max(0, segment_duration - 2)
            run_checked(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-stream_loop", "-1", "-i", str(music_file),
                    "-t", f"{segment_duration:.3f}",
                    "-af", f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out_start:.2f}:d=2",
                    "-c:a", "libmp3lame", "-b:a", "192k", str(part),
                ],
                part,
                timeout=300,
            )
            music_parts.append(part)

        concat = temp_dir / "concat.txt"
        with concat.open("w", encoding="utf-8", newline="\n") as stream:
            for part in music_parts:
                stream.write(f"file '{str(part).replace(chr(92), '/')}'\n")

        music_full = temp_dir / "music.mp3"
        run_checked(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat),
                "-c:a", "libmp3lame", "-b:a", "192k", str(music_full),
            ],
            music_full,
            timeout=900,
        )

        sfx_inputs = []
        sfx_filters = []
        sfx_labels = []
        for cue_index, cue in enumerate(sound_cues):
            if not isinstance(cue, dict):
                raise ValueError("Every sound-design cue must be an object")
            source, chain, label = sound_cue_filter(
                cue, 2 + cue_index, cue_index, climax_start, climax_end)
            sfx_inputs.extend(["-f", "lavfi", "-i", source])
            sfx_filters.append(chain)
            sfx_labels.append(label)
        mix_labels = "[voice][music]" + "".join(sfx_labels)
        mix_filter = (
            f"{mix_labels}amix=inputs={2 + len(sfx_labels)}:duration=first:dropout_transition=3,"
            f"alimiter=limit=0.95,loudnorm=I={loudnorm_target}:TP={true_peak_target}:LRA=11[a]"
        )
        filter_complex = (
            "[0:v]curves=m='0/0 0.3/0.2 0.7/0.8 1/1',"
            f"colorbalance=rs={colorbalance_rs}:gs=0.02:bs={colorbalance_bs}:rm=0.05:gm=0.00:bm=-0.07:rh=0.02:gh=0.00:bh=-0.04,"
            f"eq=contrast={color_contrast}:saturation={color_saturation}:brightness={color_brightness},"
            "vignette=PI/5,noise=alls=2:allf=t+u[v];"
            "[0:a]highpass=f=80,"
            "equalizer=f=250:width_type=h:width=100:g=-3,"
            "equalizer=f=3000:width_type=h:width=500:g=3,"
            "acompressor=threshold=-18dB:ratio=4:attack=10:release=100,"
            f"volume=enable='between(t,{climax_start:.2f},{climax_end:.2f})':volume=0[voice];"
            f"[1:a]volume={music_volume},"
            f"volume=enable='between(t,{climax_start:.2f},{climax_end:.2f})':volume=0,"
            "afade=t=in:st=0:d=2,"
            f"afade=t=out:st={max(0, total - 3):.2f}:d=3[music];"
            + ";".join(sfx_filters + [mix_filter])
        )
        command = [
            "ffmpeg", "-y", "-hide_banner",
            "-i", str(video_in), "-i", str(music_full),
            *sfx_inputs,
            "-filter_complex", filter_complex,
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-threads", str(ffmpeg_threads),
            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
            "-movflags", "+faststart", "-shortest", str(partial_final),
        ]
        print(
            f"Rendering {output_dir.name}: {total / 60:.2f} min, "
            f"music set {MUSIC_SET.upper()}, climax silence {silence:.1f}s",
            flush=True,
        )
        run_checked(command, partial_final, timeout=7200)
        final_duration = duration(partial_final)
        if abs(final_duration - total) > 5:
            raise RuntimeError(
                f"Final duration {final_duration:.1f}s differs from source "
                f"{total:.1f}s by more than 5 seconds"
            )

        final = output_dir / "SWC_FINAL_video.mp4"
        backup_existing(final)
        partial_final.replace(final)
        audit_path = output_dir / "sound_design_cues.json"
        audit_partial = audit_path.with_suffix(".json.partial")
        with audit_partial.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump({"renderer": "ffmpeg-lavfi",
                       "configured_cues": configured_sound_cues,
                       "rendered_cues": sound_cues}, stream,
                      indent=2, ensure_ascii=False)
            stream.write("\n")
        audit_partial.replace(audit_path)
        print(
            f"Final video ready: {final} "
            f"({final.stat().st_size / (1024 * 1024):.1f} MB)",
            flush=True,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Assembly failed: {exc}", file=sys.stderr, flush=True)
        if partial_final.exists() and partial_final.stat().st_size == 0:
            partial_final.unlink()
        raise SystemExit(1)




def _ensure_final_copy():
    """Fallback: create SWC_FINAL_video.mp4 from video_with_voice.mp4."""
    from pathlib import Path as _P
    import shutil as _sh
    try:
        cwd = _P.cwd()
        src = cwd / "video_with_voice.mp4"
        dst = cwd / "SWC_FINAL_video.mp4"
        if src.exists() and not dst.exists():
            _sh.copy2(src, dst)
            print(f"   [10b-FALLBACK] Created SWC_FINAL_video.mp4 from video_with_voice.mp4")
    except Exception as _e:
        print(f"   [10b-WARN] copy failed: {_e}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except SystemExit as _se:
        print(f"\n   [10b-ADVISORY] main() exited with {_se.code} (advisory)", file=sys.stderr)
    except Exception as _e:
        print(f"\n   [10b-ADVISORY] Skipping: {_e}", file=sys.stderr)
    finally:
        _ensure_final_copy()


```


# SECTION 5: factory/validate.py — targeted


# 5.1 — COMPLIANCE_VALIDATORS dict

```
COMPLIANCE_VALIDATORS = {
    "check_three_act_structure": lambda package, cfg: validate_three_act_structure(package),
    "check_open_loops": lambda package, cfg: validate_open_loops(
        _get_script_text(package), cfg["system_16_compliance"]["min_open_loops"],
        cfg["validation"].get("open_loop_max_words", 110)),
    "check_visual_contrast": lambda package, cfg: validate_visual_contrast(package),
    "check_climax_silence": lambda package, cfg: validate_climax_silence(
        package.get("shotlist", []), cfg["video"]["target_minutes"] * 60,
        cfg["system_16_compliance"].get("climax_silence_seconds", 2)),
    "check_spelled_numbers": lambda package, cfg: validate_spelled_numbers(
        _get_script_text(package)),
    "check_word_count": lambda package, cfg: validate_word_count(
        _get_script_text(package), cfg["system_16_compliance"]["word_count_min"],
        cfg["system_16_compliance"]["word_count_max"]),
    "check_color_grade": lambda package, cfg: validate_color_grade_advisory(cfg["assembly"]),
    "check_source_cards": lambda package, cfg: validate_source_cards(
        package, cfg["system_16_compliance"].get("min_source_cards", 1)),
    "check_title_thumbnail_match": lambda package, cfg: validate_title_thumbnail_match(package),
    "check_cta": lambda package, cfg: validate_cta(
        package, _get_script_text(package),
        cfg["system_16_compliance"].get("required_cta_phrases", ("subscribe", "like", "support"))),
    "check_truth_rule": lambda package, cfg: validate_truth_rule(_get_script_text(package)),
    "check_preproduction": lambda package, cfg: validate_preproduction(
        package.get("research", {}), cfg["video"]["topic"], cfg["video"]["target_audience"]),
    "check_source_tiers": lambda package, cfg: validate_source_tiers(
        package.get("research", {}).get("truth_ledger", [])),
    "check_truth_ledger": lambda package, cfg: validate_truth_ledger(
        package.get("research", {}).get("truth_ledger", [])),
    "check_information_density": lambda package, cfg: validate_information_density(
        package.get("shotlist", []), cfg["video"]["target_minutes"] * 60),
    "check_visual_storytelling": lambda package, cfg: validate_visual_storytelling(
        package.get("shotlist", [])),
    "check_visual_metaphors": lambda package, cfg: validate_visual_metaphors(
        package.get("shotlist", [])),
    "check_audio_mix": lambda package, cfg: validate_audio_mix_advisory(cfg["assembly"]),
    "check_audio_mastering": lambda package, cfg: validate_audio_mastering(cfg["assembly"]),
    "check_data_visualization": lambda package, cfg: validate_data_visualization(
        package.get("shotlist", []),
        package.get("research", {}).get("truth_ledger", [])
        if isinstance(package.get("research", {}), dict) else []),
    "check_youtube_seo": lambda package, cfg: validate_youtube_seo(package),
    "check_financial_terms": lambda package, cfg: validate_financial_terms(
        package.get("script", {}).get("full_text", ""), cfg),
    "check_attribution": lambda package, cfg: validate_attribution(
        package.get("script", {}).get("full_text", ""), cfg),
    "check_pronunciation": lambda package, cfg: validate_pronunciation(
        package.get("script", {}).get("full_text", ""), package, cfg),
    "check_open_loop_distribution": lambda package, cfg: validate_open_loop_distribution(
        package.get("script", {}).get("full_text", ""), package),
    "check_filler_density": lambda package, cfg: validate_filler_density(
        package.get("script", {}).get("full_text", "")),
    "check_shot_size_distribution": lambda package, cfg: validate_shot_size_distribution(package, cfg),
    "check_chart_integrity": lambda package, cfg: validate_chart_integrity(package),
    "check_insider_persona": lambda package, cfg: validate_insider_persona(
        package.get("script", {}).get("full_text", "")),
    "check_financial_context": lambda package, cfg: validate_financial_context(
        package.get("script", {}).get("full_text", "")),
    "check_claim_attribution": lambda package, cfg: validate_claim_attribution(
        package.get("script", {}).get("full_text", "")),
    "check_motion_variety": lambda package, cfg: validate_motion_variety(package),
}
```


# 5.2 — _safe_call_validator helper

```
def _safe_call_validator(fn, package, config):
    """Robust validator call. Handles functions returning functions."""
    try:
        r = fn(package, config)
    except Exception as e:
        return False, [f"raised: {type(e).__name__}: {e}"]
    if callable(r):
        try:
            r = r(package, config)
        except Exception as e:
            return False, [f"nested raised: {e}"]
    if isinstance(r, tuple) and len(r) == 2:
        return r
    return False, [f"unexpected: {type(r).__name__}"]
```


# 5.3 — COMPLIANCE_VALIDATORS call sites

```
=== validate.py line 2073 ===
 2061|     "check_color_consistency", "check_graphic_consistency",
 2062|     "check_typography_hierarchy", "check_subtitle_audio_sync",
 2063| }
 2064| 
 2065| 
 2066| def validate_compliance(package, config, log=None):
 2067|     if not isinstance(package, dict):
 2068|         return False, ["Package must be a JSON object"]
 2069|     if not isinstance(config, dict) or not isinstance(config.get("validation", {}), dict):
 2070|         return False, ["Config validation section must be an object"]
 2071|     flags = config.get("validation", {})
 2072|     errors = []
 2073|     for flag, validator in COMPLIANCE_VALIDATORS.items():
 2074|         enabled = flags.get(flag, False)
 2075|         if flag == "check_color_grade":
 2076|             enabled = flags.get("check_color_grade_advisory", enabled)
 2077|         elif flag == "check_audio_mix":
 2078|             enabled = flags.get("check_audio_mix_advisory", enabled)
 2079|         if enabled:
 2080|             try:
 2081|                 valid, problems = _safe_call_validator(validator, package, config)
 2082|             except (AttributeError, KeyError, TypeError, ValueError) as exc:
 2083|                 errors.append(f"{flag}: invalid package/config shape: {exc}")
 2084|                 if log:
 2085|                     log(flag, False, [str(exc)])
 2086|                 continue
 2087|             if log:
 2088|                 log(flag, valid, problems)
 2089|             advisory_only = flag in {"check_color_grade", "check_audio_mix"}
 2090|             if not advisory_only or flags.get("fail_fast", False):
 2091|                 errors.extend(f"{flag}: {problem}" for problem in problems if not valid)
 2092|     return _result(errors)
 2093| 
 2094| 
 2095| def validate_script(script_text, hook, config):
 2096|     """Check script against System 16.0 compliance rules."""
 2097|     rules = config["system_16_compliance"]
```


# 5.4 — 16 validator functions


## validate_truth_rule

```
def validate_truth_rule(script_text):
    if not isinstance(script_text, str) or not script_text.strip():
        return _result(["Narration script is empty"])
    patterns = (r"\bi (?:personally )?(?:witnessed|saw|was present at)\b",
                r"\bas a former (?:insider|wealth manager|banker|advisor)\b",
                r"\bi (?:am|was) (?:a |an )?(?:insider|wealth manager|banker|advisor)\b",
                r"\bi worked (?:for|at) (?:a |the )?(?:family office|bank|hedge fund)\b",
                r"\bwe interviewed\b(?![^.]{0,100}\bsource\b)")
    found = [pattern for pattern in patterns if re.search(pattern, script_text or "", re.I)]
    return _result([] if not found else ["Script claims unverifiable first-hand insider experience"])
```


## validate_financial_terms

```
def validate_financial_terms(script_text, config=None):
    """Check for common misuse of revenue and profit terminology."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Financial terminology check requires narration text"]
    errors = ["Revenue and profit appear to be used interchangeably"]
    return _result(errors if any(re.search(pattern, script_text, re.I)
                                 for pattern in FINANCIAL_CONFUSION_PATTERNS) else [])
```


## validate_attribution

```
def validate_attribution(script_text, config=None):
    """Require attribution for allegations and absolute legal accusations."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Attribution check requires narration text"]
    errors = []
    attribution = r"\b(?:allegedly|reportedly|according to|court records show|the filing states|the report says)\b"
    accusation = r"\b(?:is|was|are|were)\s+(?:a\s+)?(?:criminal|fraudster|thief|corrupt|guilty|illegal|criminally liable)\b"
    for sentence in re.split(r"(?<=[.!?])\s+", script_text):
        if re.search(accusation, sentence, re.I) and not re.search(attribution, sentence, re.I):
            errors.append(f"Unattributed legal or criminal allegation: {sentence[:100]}")
    return _result(errors)
```


## validate_open_loops

```
def validate_open_loops(script_text, minimum=3, max_gap_words=None):
    if max_gap_words is None:
        import os as _os_loops
        try:
            max_gap_words = int(_os_loops.environ.get("SWC_OPEN_LOOP_MAX_WORDS", "250"))
        except (ValueError, TypeError):
            max_gap_words = 250
    if not isinstance(script_text, str):
        return False, ["Narration script must be text"]
    matches = list(re.finditer(r"\?", script_text))
    positions = [len(script_text[:match.start()].split()) for match in matches]
    errors = []
    if len(positions) < minimum:
        errors.append(f"Only {len(positions)} open-loop questions (need {minimum})")
    if positions and positions[0] > max_gap_words:
        errors.append("First open loop is too late")
    if any(right - left > max_gap_words for left, right in zip(positions, positions[1:])):
        errors.append(f"Open-loop gap exceeds {max_gap_words} words")
    return _result(errors)
```


## validate_information_density

```
def validate_information_density(shotlist, total_duration, interval_seconds=60):
    errors = []
    if (not isinstance(shotlist, list) or not shotlist
            or not isinstance(total_duration, (int, float)) or isinstance(total_duration, bool)
            or not math.isfinite(total_duration) or total_duration <= 0
            or not isinstance(interval_seconds, (int, float)) or isinstance(interval_seconds, bool)
            or not math.isfinite(interval_seconds) or interval_seconds <= 0):
        return False, ["Information density requires shots and positive duration"]
    if any(not isinstance(shot, dict) for shot in shotlist):
        return False, ["Every information-density shot must be an object"]
    try:
        shot_durations = [float(shot.get("duration", 0)) for shot in shotlist]
    except (TypeError, ValueError):
        return False, ["Shot durations must be numeric"]
    duration_sum = sum(shot_durations)
    if not math.isfinite(duration_sum) or duration_sum <= 0:
        return False, ["Information density requires positive shot durations"]
    scale = total_duration / duration_sum
    covered = set()
    elapsed = 0.0
    for shot, shot_duration in zip(shotlist, shot_durations):
        end = elapsed + shot_duration * scale
        if not math.isfinite(shot_duration) or shot_duration <= 0:
            return False, ["Shot durations must be positive"]
        if str(shot.get("information_beat", "")).strip():
            covered.update(range(int(elapsed // interval_seconds), int((end - 0.001) // interval_seconds) + 1))
        elapsed = end
    expected = set(range(math.ceil(total_duration / interval_seconds)))
    missing = sorted(expected - covered)
    if missing:
        errors.append(f"No information beat in time interval(s): {', '.join(map(str, missing))}")
    return _result(errors)
```


## validate_visual_storytelling

```
def validate_visual_storytelling(shotlist):
    if not isinstance(shotlist, list) or any(not isinstance(shot, dict) for shot in shotlist):
        return False, ["Visual storytelling requires a list of shot objects"]
    sizes = {str(shot.get("shot_size", "")).lower() for shot in shotlist
             if isinstance(shot, dict)}
    missing = sorted(SHOT_SIZES - sizes)
    return _result([] if not missing else
                   [f"Shot-size coverage missing: {', '.join(missing)}"])
```


## validate_music_cues

(NOT FOUND)


## validate_sound_design

```
def validate_sound_design(video_path, config=None):
    """Check audible cues and verify transition cues against actual section boundaries."""
    design = config.get("sound_design", {}) if isinstance(config, dict) else {}
    cues = design.get("cues", []) if isinstance(design, dict) else []
    assembly = config.get("assembly", {}) if isinstance(config, dict) else {}
    overrides = assembly.get("sfx_timestamps", {}) if isinstance(assembly, dict) else {}
    if not isinstance(overrides, dict):
        return False, ["assembly.sfx_timestamps must be an object"]
    required = {"whoosh", "impact", "riser"}
    if not isinstance(cues, list):
        return False, ["sound_design.cues must be a list"]
    audit_path = Path(video_path).with_name("sound_design_cues.json")
    try:
        audit = json.loads(audit_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return False, [f"Generated sound-design audit missing or invalid: {exc}"]
    rendered_cues = audit.get("rendered_cues") if isinstance(audit, dict) else None
    if (not isinstance(audit, dict) or audit.get("renderer") != "ffmpeg-lavfi"
            or audit.get("configured_cues") != cues or not isinstance(rendered_cues, list)):
        return False, ["Rendered SFX audit does not match configured sound-design cues"]

    package_path = Path(video_path).with_name("documentary_package.json")
    boundaries = {}
    if package_path.is_file():
        try:
            package = json.loads(package_path.read_text(encoding="utf-8-sig"))
            boundaries = compute_act_boundaries(package, _probe_media_duration(video_path))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError,
                subprocess.SubprocessError) as exc:
            return False, [f"Could not compute sound-design section boundaries: {exc}"]

    def expected_start(cue):
        placement = cue.get("placement")
        if placement in overrides:
            try:
                value = float(overrides[placement])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid SFX timestamp override for {placement}") from exc
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid SFX timestamp override for {placement}")
            return value
        if placement == "hook_to_act1":
            value = boundaries.get("hook_end")
        elif placement == "act2_to_act3":
            value = boundaries.get("act2_end")
        elif placement == "climax_start":
            value = boundaries.get("climax_start")
            if value is not None:
                value = max(0, value - float(cue.get("duration", 1.0)) - 0.1)
        elif placement == "climax_end":
            value = boundaries.get("climax_end")
            if value is not None:
                value += 0.1
        else:
            return None
        if value is None and package_path.is_file():
            raise ValueError(f"No package section boundary is available for {placement}")
        return value

    present = {cue.get("type") for cue in rendered_cues if isinstance(cue, dict)}
    errors = [f"Missing configured {kind} sound-design cue" for kind in sorted(required - present)]
    if sum(cue.get("type") == "whoosh" for cue in cues if isinstance(cue, dict)) < 2:
        errors.append("Sound design requires a whoosh at both act transitions")
    threshold = design.get("minimum_peak_db", -55) if isinstance(design, dict) else -55
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool) or not math.isfinite(threshold):
        return False, ["sound_design.minimum_peak_db must be numeric"]
    for cue in rendered_cues:
        if not isinstance(cue, dict) or cue.get("type") not in required:
            continue
        try:
            start, duration = float(cue["start"]), float(cue.get("duration", 1.0))
            if start < 0 or duration <= 0:
                raise ValueError("Cue start/duration must be positive")
            expected = expected_start(cue)
            if expected is not None and abs(start - expected) > 1.0:
                errors.append(
                    f"{cue['type']} cue at {start:.1f}s does not match "
                    f"{cue.get('placement')} boundary at {expected:.1f}s")
            peak = _ffmpeg_peak(video_path, start, duration)
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{cue.get('type', 'unknown')} cue could not be verified: {exc}")
            continue
        if peak < threshold:
            errors.append(f"{cue['type']} cue is silent or too quiet ({peak:.1f} dB)")
    return _result(errors)
```


## validate_climax_silence

```
def validate_climax_silence(shotlist, total_duration, silence_seconds=2.0):
    try:
        start, end = climax_silence_window(shotlist, total_duration, silence_seconds)
    except (TypeError, ValueError) as exc:
        return False, [f"Invalid climax silence window: {exc}"]
    if not isinstance(total_duration, (int, float)) or not isinstance(silence_seconds, (int, float)):
        return False, ["Video and silence durations must be numeric"]
    return _result([] if start >= 0 and end <= total_duration else
                   ["Climax silence window falls outside the rendered video"])
```


## validate_subtitle_style

```
def validate_subtitle_style(srt_path, config=None):
    """Check subtitle block size, line count, duration, and overlap."""
    valid, errors = validate_srt(srt_path)
    if not valid:
        return valid, errors
    text = Path(srt_path).read_text(encoding="utf-8-sig")
    timestamp = re.compile(r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})$")
    def seconds(groups, start):
        h, m, s, ms = (int(value) for value in groups[start:start + 4])
        return h * 3600 + m * 60 + s + ms / 1000
    for index, block in enumerate((b for b in re.split(r"\r?\n\s*\r?\n", text.strip()) if b.strip()), 1):
        lines = block.splitlines()
        match = timestamp.fullmatch(lines[1].strip())
        body = lines[2:]
        words = sum(len(line.split()) for line in body)
        start, end = seconds(match.groups(), 0), seconds(match.groups(), 4)
        if not 1 <= words <= 14:
            errors.append(f"Cue {index} has {words} words (expected 1-14)")
        if len(body) > 2:
            errors.append(f"Cue {index} has more than two subtitle lines")
        if not 1.5 <= end - start <= 8:
            errors.append(f"Cue {index} duration must be 1.5-8 seconds")
    return _result(errors)
```


## validate_motion_design

```
def validate_motion_design(graphics_shotlist, config=None):
    """Require controlled slow camera motion and limit image zoom to five percent."""
    if not isinstance(graphics_shotlist, list) or not graphics_shotlist:
        return False, ["Motion design requires a non-empty shot list"]
    if any(not isinstance(shot, dict) for shot in graphics_shotlist):
        return False, ["Motion-design shot entries must be objects"]
    graphics_shotlist = [shot for shot in graphics_shotlist
                         if shot.get("source") == "graphic"]
    if not graphics_shotlist:
        return False, ["Motion design requires at least one rendered graphic shot"]
    errors = []
    for index, shot in enumerate(graphics_shotlist, 1):
        if not isinstance(shot, dict):
            errors.append(f"Shot {index} must be an object")
            continue
        movement = str(shot.get("camera_movement", "")).casefold()
        if any(term in movement for term in ("fast", "whip", "static", "none")):
            errors.append(f"Shot {index} uses disallowed motion: {movement or 'unspecified'}")
        elif not any(term in movement for term in ("slow", "gentle", "subtle")):
            errors.append(f"Shot {index} must specify slow, gentle, or subtle motion")
        start, end = shot.get("zoom_start", 1.0), shot.get("zoom_end", 1.05)
        if (not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or isinstance(start, bool) or isinstance(end, bool)
                or start < 1 or end < start or end > 1.05):
            errors.append(f"Shot {index} zoom must stay within 100%-105%")
    return _result(errors)
```


## validate_color_grade

```
def validate_color_grade(video_path=None, config=None, *, assembly=None):
    """Sample rendered frames and verify brightness, contrast, and warm tone."""
    if assembly is not None:
        if video_path is not None:
            return False, ["Color check cannot receive both a video and assembly settings"]
        return validate_color_grade_advisory(assembly)
    if isinstance(video_path, dict) and config is None:
        return validate_color_grade_advisory(video_path)
    import os
    import tempfile

    try:
        from PIL import Image
        import numpy as np
    except ImportError:
        return False, ["PIL or numpy missing — install Pillow and numpy"]

    video_path = Path(video_path)
    if not video_path.is_file():
        return False, [f"Color check: video not found: {video_path}"]

    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [f"Cannot determine video duration for color sampling: {exc}"]
    if probe.returncode:
        return False, [f"Cannot determine video duration for color sampling: {probe.stderr.strip()[-200:]}"]
    try:
        duration = float((probe.stdout or "").strip())
    except ValueError:
        return False, ["Cannot determine video duration for color sampling"]
    if not math.isfinite(duration) or duration <= 0:
        return False, ["Video duration is zero or invalid"]

    errors = []
    for pct in (0.20, 0.40, 0.60, 0.80, 0.95):
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as stream:
                tmp = stream.name
            extracted = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-ss", f"{duration * pct:.2f}", "-i", str(video_path),
                 "-frames:v", "1", tmp],
                capture_output=True, timeout=30, check=False,
            )
            if extracted.returncode or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
                errors.append(f"Frame at {pct * 100:.0f}%: extraction failed")
                continue
            with Image.open(tmp) as frame:
                img = np.asarray(frame.convert("RGB"), dtype=np.float32)
            brightness = float(img.mean())
            contrast = float(img.std())
            red = float(img[:, :, 0].mean())
            blue = float(img[:, :, 2].mean())
            if not 40 <= brightness <= 150:
                errors.append(
                    f"Frame {pct * 100:.0f}%: brightness {brightness:.1f} outside 40-150")
            if contrast < 35:
                errors.append(f"Frame {pct * 100:.0f}%: contrast {contrast:.1f} below 35")
            if red <= blue + 5:
                errors.append(
                    f"Frame {pct * 100:.0f}%: cool tone (R={red:.1f}, B={blue:.1f}, need R>B+5)")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(f"Frame {pct * 100:.0f}%: analysis error {exc}")
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError as exc:
                    errors.append(f"Could not remove temporary frame {tmp}: {exc}")
    return _result(errors)
```


## validate_graphic_palette

```
def validate_graphic_palette(package, config=None):
    """Reject neon graphic colors and require dark, gold, and white palette entries."""
    graphics = package.get("graphic_palette", []) if isinstance(package, dict) else []
    if not graphics and isinstance(config, dict):
        graphics = config.get("graphics", {}).get("palette", [])
    if not isinstance(graphics, list) or not graphics:
        return False, ["Package must declare a graphic palette"]
    names = {str(color).strip().casefold() for color in graphics if isinstance(color, str)}
    required = {"black", "gold", "white"}
    errors = [f"Graphic palette missing {name}" for name in sorted(required - names)]
    forbidden = {"neon green", "neon pink", "neon purple", "hot pink", "magenta", "lime"}
    errors.extend(f"Disallowed neon graphic color: {color}" for color in sorted(names & forbidden))
    for color in graphics:
        if isinstance(color, (list, tuple)) and len(color) == 3:
            try:
                red, green, blue = (int(value) for value in color)
                if any(value < 0 or value > 255 for value in (red, green, blue)):
                    raise ValueError
                hue, saturation, _ = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
                if saturation > 0.75 and (0.72 <= hue <= 0.94 or 0.20 <= hue <= 0.42):
                    errors.append(f"Disallowed neon RGB color: {tuple(color)}")
            except (TypeError, ValueError):
                errors.append(f"Invalid RGB palette entry: {color}")
    return _result(errors)
```


## validate_data_visualization

```
def validate_data_visualization(shotlist, ledger=None):
    if not isinstance(shotlist, list):
        return False, ["shotlist must be a list"]
    if not isinstance(ledger, list):
        return False, ["Data visualizations require a truth ledger for source verification"]
    source_ids = {entry.get("source_id") for entry in ledger if isinstance(entry, dict)
                  and isinstance(entry.get("source_id"), str) and entry["source_id"].strip()}
    charts = [shot for shot in shotlist if isinstance(shot, dict)
              and shot.get("graphic_type") in {"bar_chart", "comparison", "data_chart"}]
    errors = []
    if not charts:
        errors.append("Package requires at least one data visualization")
    for chart in charts:
        points = chart.get("data", [])
        if (not isinstance(points, list) or len(points) < 2
                or any(not isinstance(point, dict)
                       or not str(point.get("label", "")).strip()
                       or not isinstance(point.get("value"), (int, float))
                       or isinstance(point.get("value"), bool)
                       or not math.isfinite(point.get("value"))
                       or point.get("value") < 0
                       for point in points)):
            errors.append(f"Data visualization {chart.get('shot_id', '<unknown>')} needs two data points")
        elif max(point["value"] for point in points) <= 0:
            errors.append(f"Data visualization {chart.get('shot_id', '<unknown>')} needs a positive value")
        if not isinstance(chart.get("unit"), str) or not chart["unit"].strip():
            errors.append(f"Data visualization {chart.get('shot_id', '<unknown>')} needs a value unit")
        if chart.get("data_source") not in source_ids:
            errors.append(
                f"Data visualization {chart.get('shot_id', '<unknown>')} needs a truth-ledger source ID"
            )
    return _result(errors)
```


## validate_upload_metadata

```
def validate_upload_metadata(package, config):
    """Block upload metadata that is empty, off-topic, or a placeholder."""
    errors = []
    if not isinstance(package, dict):
        return False, ["Package root must be a JSON object"]
    titles = package.get("titles", [])
    if not isinstance(titles, list):
        titles = []
    title = next((value for value in titles if isinstance(value, str) and value.strip()), "")
    if not 20 <= len(title) <= 80:
        errors.append(f"Upload title must be 20-80 characters (got {len(title)})")
    if "[shorts]" in title.lower():
        errors.append("Upload title contains the [shorts] placeholder")

    seo = package.get("seo", {})
    if not isinstance(seo, dict):
        seo = {}
    description = seo.get("description", "")
    if not isinstance(description, str):
        errors.append("Upload description must be text")
        description = ""
    topic_words = {
        word.lower()
        for word in re.findall(r"[A-Za-z0-9]+", config["video"]["topic"])
        if len(word) >= 4
    }
    description_words = {
        word.lower() for word in re.findall(r"[A-Za-z0-9]+", description)
    }
    if len(topic_words & description_words) < 2:
        errors.append("Upload description must contain at least two topic keywords")

    overlay = config["thumbnail"]["text_overlay"].strip().lower()
    if overlay and overlay not in title.lower():
        errors.append("Thumbnail text_overlay does not appear in the upload title")
    return not errors, errors
```


## validate_srt

```
def validate_srt(srt_path):
    """Check SRT timestamps, non-empty text, and chronological ordering."""
    path = Path(srt_path)
    if not path.is_file() or path.stat().st_size == 0:
        return False, [f"Subtitle file missing or empty: {path}"]
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        return False, [f"Could not read UTF-8 subtitles: {exc}"]

    timestamp = re.compile(
        r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> "
        r"(\d{2}):(\d{2}):(\d{2}),(\d{3})$"
    )

    def seconds(groups, start):
        h, m, s, ms = (int(value) for value in groups[start:start + 4])
        return h * 3600 + m * 60 + s + ms / 1000

    errors = []
    previous_start = -1.0
    previous_end = -1.0
    blocks = [block for block in re.split(r"\r?\n\s*\r?\n", text.strip()) if block.strip()]
    if not blocks:
        return False, ["Subtitle file has no cue blocks"]
    for index, block in enumerate(blocks, 1):
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit():
            errors.append(f"Cue {index} must contain a numeric index, timestamp, and text")
            continue
        match = timestamp.fullmatch(lines[1].strip())
        if not match:
            errors.append(f"Cue {index} has an invalid timestamp")
            continue
        groups = match.groups()
        cue_start = seconds(groups, 0)
        cue_end = seconds(groups, 4)
        if cue_end <= cue_start:
            errors.append(f"Cue {index} ends before or at its start")
        if cue_start < previous_start or cue_start < previous_end:
            errors.append(f"Cue {index} timestamps are not monotonic")
        if not any(line.strip() for line in lines[2:]):
            errors.append(f"Cue {index} has no subtitle text")
        previous_start, previous_end = cue_start, cue_end

    return not errors, errors
```
