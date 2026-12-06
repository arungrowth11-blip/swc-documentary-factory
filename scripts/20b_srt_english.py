import os
"""
English SRT from actual script text
Timing distributed based on voice duration
"""
import json
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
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

if not script:
    print("❌ No script text")
    exit(1)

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
print("📝 ENGLISH SUBTITLES")
print("=" * 74)
print(f"📁 Package: {out_dir.name}")
print(f"🎙️ Voice: {duration:.2f}s ({duration/60:.2f} min)")
print(f"📄 Script words: {len(script.split())}")
print()

# Keep each subtitle block between six and fourteen words, including short tails.
words = script.split()
block_count = max(1, round(len(words) / 10))
while block_count > 1 and len(words) // block_count < 6:
    block_count -= 1
base_size, extra = divmod(len(words), block_count)
blocks, cursor = [], 0
for index in range(block_count):
    size = base_size + (1 if index < extra else 0)
    blocks.append(" ".join(words[cursor:cursor + size]))
    cursor += size

total_characters = sum(len(block) for block in blocks)

print(f"✂️  Blocks: {len(blocks)}")
print(f"📖 Reading speed: {total_characters / duration:.1f} characters/sec")
print()

def fmt(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int((t - int(t)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

srt = []
t = 0.0
for i, block in enumerate(blocks, 1):
    dur = duration * len(block) / total_characters
    start, end = t, min(t + dur, duration)
    srt.append(str(i))
    srt.append(f"{fmt(start)} --> {fmt(end)}")
    srt.append(block)
    srt.append("")
    t = end

content = "\n".join(srt)

def _wrap_en_54(s, cap=54):
    out = []
    for blk in s.strip().split("\n\n"):
        ls = blk.splitlines()
        if len(ls) < 3: continue
        txt = " ".join(" ".join(ls[2:]).split())
        wds, lines, cur = txt.split(), [], ""
        for w in wds:
            cand = w if not cur else f"{cur} {w}"
            if len(cand) <= cap:
                cur = cand
            else:
                if cur: lines.append(cur)
                cur = w
        if cur: lines.append(cur)
        out.append(ls[0] + "\n" + ls[1] + "\n" + "\n".join(lines))
    return "\n\n".join(out) + ("\n" if out else "")

for _v in ("content", "srt_content", "srt_text", "output_text"):
    if _v in locals() and isinstance(locals()[_v], str) and "-->" in locals()[_v]:
        locals()[_v] = _wrap_en_54(locals()[_v], 54)
if "content" in locals() and isinstance(content, str) and "-->" in content:
    content = _wrap_en_54(content, 54)
output = out_dir / "subtitles_en.srt"
temporary = output.with_name(output.name + ".tmp")
with open(temporary, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)
if not temporary.is_file() or temporary.stat().st_size == 0:
    raise IOError(f"Subtitle write was empty: {temporary}")
temporary.replace(output)

print("=" * 74)
print("✅ ENGLISH SRT CREATED")
print("=" * 74)
print()
print("📄 First 500 chars:")
print("-" * 74)
print(content[:500])
print("-" * 74)
print()
print(f"💾 {output}")
print(f"📊 {output.stat().st_size / 1024:.1f} KB")
print()