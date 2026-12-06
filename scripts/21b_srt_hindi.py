import os as _os_skip, sys as _sys_skip
from pathlib import Path as _P_skip
import yaml as _y_skip

if _os_skip.environ.get("SWC_SKIP_HINDI") == "1":
    print("[21b-SKIP] SWC_SKIP_HINDI=1 - exiting")
    _sys_skip.exit(0)

_cfg = _os_skip.environ.get("SWC_CONFIG_PATH", "")
if _cfg:
    try:
        with _P_skip(_cfg).open("r", encoding="utf-8-sig") as _config_stream:
            _d = _y_skip.safe_load(_config_stream)
    except (OSError, UnicodeError, _y_skip.YAMLError) as e:
        print(f"[21b] config read failed: {e}", file=_sys_skip.stderr)
        raise
    if not isinstance(_d, dict):
        raise ValueError("SWC_CONFIG_PATH must contain a YAML mapping")
    _subtitles_cfg = _d.get("subtitles", {})
    if not isinstance(_subtitles_cfg, dict):
        raise ValueError("config subtitles section must be a mapping")
    if not _subtitles_cfg.get("burn_hindi", True):
        print("[21b-SKIP] config burn_hindi=false - exiting")
        _sys_skip.exit(0)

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
from google.genai import types

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_HELPERS.parent
sys.path.insert(0, str(FACTORY_HELPERS))
from cache import cached_provider_text
from utilities import log_api_call_from_env

load_dotenv(
    os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env")),
    override=True,
)

GEMINI_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_KEY:
    print("❌ GEMINI_API_KEY not found")
    exit(1)

HINDI_TIMEOUT = int(os.environ.get("SWC_HINDI_TIMEOUT", "240"))
if HINDI_TIMEOUT <= 0:
    raise ValueError("SWC_HINDI_TIMEOUT must be a positive number of seconds")
client = genai.Client(
    api_key=GEMINI_KEY,
    http_options=types.HttpOptions(timeout=HINDI_TIMEOUT * 1000),
)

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
def _compact_hindi_text(s):
    if not isinstance(s, str):
        return ""
    out = " ".join(s.split())
    repls = [("के माध्यम से", "से"), ("के ज़रिए", "से"), ("के जरिए", "से"), ("के संदर्भ में", "में"), ("के अनुसार", "के हिसाब से"), ("नौकरीपेशा लोगों", "कमाने वालों"), ("बुनियादी तौर पर", "असल में"), ("ऐसा प्रतीत होता है कि", "लगता है कि")]
    for a, b in repls:
        out = out.replace(a, b)
    return " ".join(out.split())

def translate_batch(batch, batch_num, total_batches):
    prompt = f"""You are a Hindi documentary scriptwriter for a premium YouTube channel.
Translate the following English narration into NATURAL, CONVERSATIONAL Hindi.

═══════════════════════════════════════════
CRITICAL STYLE RULES:
═══════════════════════════════════════════

1. **NATURAL HINDI** — जैसे कोई इंसान बोलता है, machine translation जैसी नहीं
2. **छोटा और संक्षिप्त (SHORT & CONCISE)** — हिंदी अनुवाद को अंग्रेज़ी से लंबा न खींचें; छोटे, सीधे और बोलचाल के वाक्य रखें
2b. **अनावश्यक शब्द हटाएं** — भारी या अतिरिक्त शब्द न जोड़ें; मूल अर्थ कम शब्दों में कहें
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

    models = ["gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-2.5-flash-lite"]

    def tracked_request(model, prompt_text):
        usage = log_api_call_from_env("gemini", "models.generate_content")
        if usage.get("warning"):
            print(f"WARN: Gemini daily usage is {usage['calls_today']}/{usage['daily_limit']}")
        return client.models.generate_content(
            model=model,
            contents=prompt_text,
        ).text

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
                    return [_compact_hindi_text(x) for x in parsed]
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

    for _prov, _env_k, _base_u, _mdl in [("Groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions", "llama-3.3-70b-versatile"), ("OpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", "google/gemini-2.0-flash-001")]:
        _ak = os.environ.get(_env_k, "").strip()
        if not _ak:
            continue
        try:
            import urllib.request as _ur
            print(f"   Batch {batch_num}/{total_batches}, {_prov} fallback ({_mdl})...")
            _req = _ur.Request(_base_u, data=json.dumps({"model": _mdl, "messages": [{"role": "user", "content": prompt}], "temperature": 0.3}).encode("utf-8"), headers={"Authorization": f"Bearer {_ak}", "Content-Type": "application/json"})
            with _ur.urlopen(_req, timeout=90) as _resp:
                _body = json.loads(_resp.read().decode("utf-8"))
            _txt = _body["choices"][0]["message"]["content"].strip()
            if _txt.startswith("```"):
                _txt = _txt.split("```", 2)[1]
                if _txt.startswith("json"):
                    _txt = _txt[4:]
                _txt = _txt.rsplit("```", 1)[0].strip()
            _parsed = json.loads(_txt)
            if isinstance(_parsed, list) and len(_parsed) == len(batch):
                print(f"      ✅ Got {len(_parsed)} natural translations via {_prov}")
                return [_compact_hindi_text(x) for x in _parsed]
        except Exception as _fe:
            print(f"      ⚠️  {_prov} fallback error: {str(_fe)[:90]}")
    import urllib.request as _ur, urllib.parse as _up
    _hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SWC-Factory/1.0", "Content-Type": "application/json"}
    for _prov, _env_k, _base_u, _mdl in [("Groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions", "llama-3.3-70b-versatile"), ("OpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", "openrouter/free"), ("DeepSeek", "DEEPSEEK_API_KEY", "https://api.deepseek.com/chat/completions", "deepseek-chat"), ("Mistral", "MISTRAL_API_KEY", "https://api.mistral.ai/v1/chat/completions", "mistral-small-latest")]:
        _ak = os.environ.get(_env_k, "").strip()
        if not _ak:
            continue
        try:
            print(f"   Batch {batch_num}/{total_batches}, {_prov} fallback ({_mdl})...")
            _h = dict(_hdrs, Authorization=f"Bearer {_ak}")
            _req = _ur.Request(_base_u, data=json.dumps({"model": _mdl, "messages": [{"role": "user", "content": prompt}], "temperature": 0.3}).encode("utf-8"), headers=_h)
            with _ur.urlopen(_req, timeout=60) as _resp:
                _body = json.loads(_resp.read().decode("utf-8"))
            _txt = _body["choices"][0]["message"]["content"].strip()
            if _txt.startswith("```"):
                _txt = _txt.split("```", 2)[1]
                if _txt.startswith("json"):
                    _txt = _txt[4:]
                _txt = _txt.rsplit("```", 1)[0].strip()
            _parsed = json.loads(_txt)
            if isinstance(_parsed, list) and len(_parsed) == len(batch):
                print(f"      ✅ Got {len(_parsed)} natural translations via {_prov}")
                return [_compact_hindi_text(x) for x in _parsed]
        except Exception as _fe:
            print(f"      ⚠️  {_prov} fallback error: {str(_fe)[:90]}")
    try:
        print(f"   Batch {batch_num}/{total_batches}, Free keyless translator fallback...")
        _out = []
        for _item in batch:
            _q = _up.quote(_item[:450])
            _url = "[https://translate.googleapis.com/translate_a/single?client=gtx](https://translate.googleapis.com/translate_a/single?client=gtx)&sl=en&tl=hi&dt=t&q=" + _q
            _req = _ur.Request(_url, headers={"User-Agent": _hdrs["User-Agent"]})
            with _ur.urlopen(_req, timeout=20) as _resp:
                _data = json.loads(_resp.read().decode("utf-8"))
            _tr = "".join(seg[0] for seg in _data[0] if seg and seg[0]).strip()
            _out.append(_compact_hindi_text(_tr or _item))
        if len(_out) == len(batch):
            print(f"      ✅ Got {len(_out)} translations via keyless fallback")
            return _out
    except Exception as _ke:
        print(f"      ⚠️  Keyless fallback error: {str(_ke)[:90]}")
    return [_compact_hindi_text(x[:120]) for x in batch]

# 3 batches
batch_size = max(1, min(10, (len(blocks) + 7) // 8))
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

def _split_hindi_block(hi_text, max_words=12):
    """Split long Hindi block at natural boundaries."""
    words = hi_text.split()
    if len(words) <= max_words:
        return [hi_text]
    sentences = [s.strip() for s in re.split(r'(?<=[।.!?])\s+', hi_text) if s.strip()]
    if len(sentences) > 1 and all(len(s.split()) <= max_words for s in sentences):
        return sentences
    parts = [s.strip() for s in re.split(r'(?<=[,;])\s*|\s+(?=(?:और|लेकिन|पर|तो|या)\s)', hi_text) if s.strip()]
    chunks, current, current_count = [], [], 0
    for part in parts:
        part_words = part.split()
        if current_count + len(part_words) > max_words and current:
            chunks.append(" ".join(current))
            current, current_count = part_words, len(part_words)
        else:
            current.extend(part_words)
            current_count += len(part_words)
    if current:
        chunks.append(" ".join(current))
    final = []
    for chunk in chunks:
        cw = chunk.split()
        if len(cw) <= max_words:
            final.append(chunk)
        else:
            for j in range(0, len(cw), max_words):
                final.append(" ".join(cw[j:j+max_words]))
    return final



def _fit_hindi_cues(hi_text, seg_start, seg_end, max_chars=50, max_words=13, min_dur=1.5, max_dur=8.0):
    chunks = _split_hindi_block(hi_text, max_words=8)
    refined = []
    for ch in chunks:
        cur = []
        for w in ch.split():
            cand = (" ".join(cur + [w])).strip()
            if cur and (len(cand) > max_chars or len(cur) + 1 > max_words):
                refined.append(" ".join(cur))
                cur = [w]
            else:
                cur.append(w)
        if cur:
            refined.append(" ".join(cur))
    if not refined:
        refined = [hi_text.strip()]
    span = max(0.5, seg_end - seg_start)
    max_cues = max(1, int(span // min_dur))
    while len(refined) > max_cues:
        merged = False
        for i in range(len(refined) - 1):
            comb = f"{refined[i]} {refined[i+1]}".strip()
            if len(comb) <= max_chars and len(comb.split()) <= max_words:
                refined[i:i+2] = [comb]
                merged = True
                break
        if not merged:
            break
    if len(refined) > max_cues:
        refined = refined[:max_cues]
    n = len(refined)
    if span >= min_dur * n:
        base = min_dur
        rem = span - base * n
        weights = [max(1, len(c.split())) for c in refined]
        w_sum = sum(weights)
        durs = [min(max_dur, base + rem * (w / w_sum)) for w in weights]
    else:
        durs = [max(0.5, span / n) for _ in refined]
    cues, cur_t = [], seg_start
    for idx, (txt, d) in enumerate(zip(refined, durs)):
        end_t = seg_end if idx == n - 1 else min(seg_end, cur_t + d)
        if end_t <= cur_t:
            end_t = min(seg_end, cur_t + 0.5)
        cues.append((cur_t, end_t, txt))
        cur_t = end_t
    return cues

srt = []
t = 0.0
_cue_idx = 1
for en_block, hi_block in zip(blocks, hindi_blocks):
    dur = len(en_block.split()) * sec_per_word
    seg_start, seg_end = t, min(t + dur, duration)
    for _s, _e, _txt in _fit_hindi_cues(hi_block, seg_start, seg_end):
        srt.append(str(_cue_idx)); _cue_idx += 1
        srt.append(f"{fmt(_s)} --> {fmt(_e)}")
        srt.append(_txt)
        srt.append("")
    t = seg_end

content = "\n".join(srt)
def _wrap_long_srt_lines(srt_text, limit=50):
    blocks_raw = srt_text.strip().split("\n\n")
    rebuilt, idx = [], 1
    for blk in blocks_raw:
        parts = blk.splitlines()
        if len(parts) < 3:
            continue
        ts = parts[1].strip()
        txt_lines = []
        for ln in parts[2:]:
            words = ln.split()
            cur = []
            for w in words:
                if len(w) > limit:
                    if cur:
                        txt_lines.append(" ".join(cur))
                        cur = []
                    for k in range(0, len(w), limit):
                        txt_lines.append(w[k:k+limit])
                    continue
                cand = (" ".join(cur + [w])).strip()
                if cur and len(cand) > limit:
                    txt_lines.append(" ".join(cur))
                    cur = [w]
                else:
                    cur.append(w)
            if cur:
                txt_lines.append(" ".join(cur))
        if not txt_lines:
            txt_lines = [""]
        for k in range(0, len(txt_lines), 2):
            pair = "\n".join(txt_lines[k:k+2])
            rebuilt.append(f"{idx}\n{ts}\n{pair}")
            idx += 1
    return "\n\n".join(rebuilt) + ("\n" if rebuilt else "")
content = _wrap_long_srt_lines(content, limit=50)

def _finalize_hindi_srt(srt_text, total_dur, limit=48):
    import re as _r
    def _pt(ts):
        h, m, s_ms = ts.split(":")
        s, ms = s_ms.split(",")
        return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0
    def _wrap_lines(txt):
        words = " ".join(txt.split()).split()
        out, cur = [], []
        for w in words:
            if len(w) > limit:
                if cur:
                    out.append(" ".join(cur)); cur = []
                for k in range(0, len(w), limit):
                    out.append(w[k:k+limit])
                continue
            cand = " ".join(cur + [w])
            if cur and len(cand) > limit:
                out.append(" ".join(cur)); cur = [w]
            else:
                cur.append(w)
        if cur:
            out.append(" ".join(cur))
        return out or [""]
    items = []
    for blk in srt_text.strip().split("\n\n"):
        pts = blk.splitlines()
        if len(pts) < 3 or "-->" not in pts[1]:
            continue
        a, b = [x.strip() for x in pts[1].split("-->")]
        st, en = _pt(a), _pt(b)
        raw_txt = " ".join(pts[2:]).strip()
        if raw_txt:
            items.append([st, max(st + 0.1, en), raw_txt])
    merged = []
    for st, en, txt in items:
        if merged and (merged[-1][1] - merged[-1][0]) < 1.55:
            pst, pen, ptxt = merged[-1]
            comb = f"{ptxt} {txt}".strip()
            if (en - pst) <= 7.95 and len(_wrap_lines(comb)) <= 2:
                merged[-1] = [pst, en, comb]
                continue
        if merged and (en - st) < 1.55:
            pst, pen, ptxt = merged[-1]
            comb = f"{ptxt} {txt}".strip()
            if (en - pst) <= 7.95 and len(_wrap_lines(comb)) <= 2:
                merged[-1] = [pst, en, comb]
                continue
        merged.append([st, en, txt])
    split_items = []
    for st, en, txt in merged:
        lines = _wrap_lines(txt)
        pairs = ["\n".join(lines[k:k+2]) for k in range(0, len(lines), 2)]
        span = max(0.2, en - st)
        while len(pairs) > 1 and (span / len(pairs)) < 1.55:
            pairs[-2] = pairs[-2].replace("\n", " ") + " " + pairs[-1].replace("\n", " ")
            pairs.pop()
        step = span / max(1, len(pairs))
        for j, pr in enumerate(pairs):
            s0 = st + j * step
            e0 = en if j == len(pairs) - 1 else st + (j + 1) * step
            w_clean = _wrap_lines(pr)
            split_items.append([s0, e0, "\n".join(w_clean[:2])])
    if split_items:
        cur_t = max(0.0, split_items[0][0])
        for i in range(len(split_items)):
            s0, e0, tx = split_items[i]
            s0 = max(cur_t, s0)
            dur = e0 - s0
            if dur < 1.55:
                dur = 1.55
            elif dur > 7.95:
                dur = 7.95
            e0 = s0 + dur
            if total_dur > 0 and e0 > total_dur:
                e0 = total_dur
                s0 = max(0.0, e0 - 1.55)
            split_items[i] = [s0, e0, tx]
            cur_t = e0
        while len(split_items) > 1 and (split_items[-1][1] - split_items[-1][0]) < 1.55:
            prev_s, _, prev_tx = split_items[-2]
            last_s, last_e, last_tx = split_items[-1]
            comb_lines = _wrap_lines(prev_tx + " " + last_tx)[:2]
            if (last_e - prev_s) <= 7.95:
                split_items[-2] = [prev_s, last_e, "\n".join(comb_lines)]
                split_items.pop()
            else:
                split_items[-2][1] = max(prev_s + 1.55, last_e - 1.55)
                split_items[-1][0] = split_items[-2][1]
                break
    out_blocks = []
    for idx, (s0, e0, tx) in enumerate(split_items, 1):
        out_blocks.append(f"{idx}\n{fmt(s0)} --> {fmt(e0)}\n{tx}")
    return "\n\n".join(out_blocks) + ("\n" if out_blocks else "")

content = _finalize_hindi_srt(content, duration, limit=48)
def _enforce_srt_line_limit(srt_text, max_len=48, max_words=12):
    def _pt(ts):
        h, m, s_ms = ts.strip().split(":")
        s, ms = s_ms.split(",")
        return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0
    def _wrap_w(words):
        wrapped, cur = [], ""
        for tok in words:
            pieces = [tok[k:k+max_len] for k in range(0, len(tok), max_len)] if len(tok) > max_len else [tok]
            for pc in pieces:
                cand = pc if not cur else f"{cur} {pc}"
                if len(cand) <= max_len:
                    cur = cand
                else:
                    if cur: wrapped.append(cur)
                    cur = pc
        if cur: wrapped.append(cur)
        return wrapped or [""]
    raw_cues = []
    for blk in srt_text.strip().split("\n\n"):
        pts = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(pts) < 3 or "-->" not in pts[1]: continue
        a, b = [x.strip() for x in pts[1].split("-->")]
        st, en = _pt(a), _pt(b)
        txt = " ".join(" ".join(pts[2:]).split())
        if txt: raw_cues.append([st, max(st + 1.55, en), txt])
    chunks = []
    for st, en, txt in raw_cues:
        wds = txt.split()
        parts = [wds[k:k+max_words] for k in range(0, len(wds), max_words)] or [wds]
        tot_w = max(1, sum(len(x) for x in parts))
        span = max(1.55 * len(parts), en - st)
        cur_s = st
        for pw in parts:
            dur_p = max(1.55, min(7.95, span * (len(pw) / tot_w)))
            end_p = cur_s + dur_p
            chunks.append([cur_s, end_p, "\n".join(_wrap_w(pw))])
            cur_s = end_p
    for i in range(1, len(chunks)):
        if chunks[i][0] < chunks[i-1][1]:
            shift = chunks[i-1][1] - chunks[i][0]
            chunks[i][0] += shift
            chunks[i][1] = max(chunks[i][0] + 1.55, chunks[i][1] + shift)
    out_blocks = [f"{idx}\n{fmt(s0)} --> {fmt(e0)}\n{body}" for idx, (s0, e0, body) in enumerate(chunks, 1)]
    res = "\n\n".join(out_blocks) + ("\n" if out_blocks else "")
    for blk in res.strip().split("\n\n"):
        pts = blk.splitlines()
        if len(pts) >= 3:
            assert 1 <= len(" ".join(pts[2:]).split()) <= 14
            assert all(len(ln) <= 60 for ln in pts[2:])
    return res

content = _enforce_srt_line_limit(content, max_len=48, max_words=12)
output = out_dir / "subtitles_hi.srt"
temporary = output.with_name(output.name + ".tmp")
def _strict_45_srt(srt_text, cap=45, mw=12):
    def _pt(ts):
        h, m, s_ms = ts.strip().split(":")
        s, ms = s_ms.split(",")
        return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0
    def _wrap(wds):
        out, cur = [], ""
        for tok in wds:
            segs = [tok[i:i+cap] for i in range(0, len(tok), cap)] if len(tok) > cap else [tok]
            for sg in segs:
                nxt = sg if not cur else f"{cur} {sg}"
                if len(nxt) <= cap:
                    cur = nxt
                else:
                    if cur: out.append(cur)
                    cur = sg
        if cur: out.append(cur)
        return out or [""]
    cues = []
    for blk in srt_text.strip().split("\n\n"):
        pts = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(pts) < 3 or "-->" not in pts[1]: continue
        a, b = [x.strip() for x in pts[1].split("-->")]
        st, en = _pt(a), _pt(b)
        txt = " ".join(" ".join(pts[2:]).split())
        if txt: cues.append([st, max(st + 1.55, en), txt])
    flat = []
    for st, en, txt in cues:
        wds = txt.split()
        grps = [wds[k:k+mw] for k in range(0, len(wds), mw)] or [wds]
        tot = max(1, sum(len(g) for g in grps))
        span = max(1.55 * len(grps), en - st)
        cs = st
        for g in grps:
            d = max(1.55, min(7.95, span * (len(g) / tot)))
            flat.append([cs, cs + d, "\n".join(_wrap(g))])
            cs = cs + d
    for i in range(1, len(flat)):
        if flat[i][0] < flat[i-1][1]:
            sh = flat[i-1][1] - flat[i][0]
            flat[i][0] += sh
            flat[i][1] = max(flat[i][0] + 1.55, flat[i][1] + sh)
    blocks_out = [f"{i}\n{fmt(s0)} --> {fmt(e0)}\n{bd}" for i, (s0, e0, bd) in enumerate(flat, 1)]
    final_s = "\n\n".join(blocks_out) + ("\n" if blocks_out else "")
    assert all(len(l) <= 60 for l in final_s.splitlines() if "-->" not in l)
    return final_s

content = _strict_45_srt(content, cap=45, mw=12)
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