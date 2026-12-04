"""
================================================================
SWC GRAPHICS ENRICHER
================================================================
Enriches explicitly graphic shots with LLM-powered type selection
and rich descriptions. AI video shots remain video assets.

FEATURES:
  ✓ LLM (Groq) analyzes each shot → best graphic_type
  ✓ Batch processing — 1 API call for all shots
  ✓ Rich descriptions (not dummy defaults)
  ✓ Handles existing "graphic" shots too (fills gaps)
  ✓ Keyword fallback if LLM fails
  ✓ Validates against 08b supported types
  ✓ Auto-fixes invalid types
  ✓ Backup of original shotlist
  ✓ Preview of planned conversions
  ✓ Detailed validation report

SUPPORTED TYPES (must match 08b_generate_graphics_universal):
  bar_chart, big_number, flow_diagram, timeline, comparison,
  equation, concept, document, logo, summary

USAGE:
  python 01e_convert_ai_to_graphics.py

OUTPUT:
  - Updated documentary_package.json
  - Updated shotlist.txt
  - validation_report.txt (appends)
================================================================
"""

import os
import sys
import json
import time
import shutil
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from openai import OpenAI

REPO_ROOT = Path(__file__).resolve().parents[1]
_VK_BRIDGE = REPO_ROOT / "factory" / "visualkit_render_bridge.py"
_configured_visualkit_python = os.environ.get("SWC_VISUALKIT_PYTHON", "").strip()
if _configured_visualkit_python:
    _VK_PYTHON = Path(_configured_visualkit_python).expanduser()
else:
    _local_venv_python = (
        REPO_ROOT / "venv312" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    _VK_PYTHON = _local_venv_python if _local_venv_python.is_file() else Path(sys.executable)
VISUALKIT_AVAILABLE = _VK_PYTHON.is_file() and _VK_BRIDGE.is_file()
if VISUALKIT_AVAILABLE:
    print(f"[01e] visualkit bridge detected ({_VK_PYTHON})")
    print("[visualkit] extended timeout to 180s per shot")
else:
    print("[01e] visualkit bridge not available — static graphics fallback")

FACTORY_HELPERS = Path(__file__).resolve().parent.parent / "factory"
sys.path.insert(0, str(FACTORY_HELPERS))
from utilities import log_api_call_from_env


def render_visualkit_clip(spec: dict, output_path: str) -> bool:
    """Render visualkit clip via venv312 subprocess bridge. Returns True on success."""
    import json as _js_vk
    import subprocess as _sp_vk
    from pathlib import Path as _P_vk

    if not VISUALKIT_AVAILABLE:
        return False

    output = _P_vk(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    spec_tmp = output.with_suffix(".spec.json")
    source_tmp = None
    bridge_spec = dict(spec)
    try:
        if spec.get("html"):
            source_tmp = output.with_suffix(".source.html")
            source_tmp.write_text(spec["html"], encoding="utf-8")
            bridge_spec.update(type="coded", source=str(source_tmp))
        elif spec.get("bundle_path") and not spec.get("source"):
            bridge_spec.update(type="coded", source=str(spec["bundle_path"]))

        spec_tmp.write_text(
            _js_vk.dumps(bridge_spec, ensure_ascii=False), encoding="utf-8"
        )
    except Exception as exc:
        print(f"[01e] could not write visualkit spec: {exc}")
        for temporary in (spec_tmp, source_tmp):
            try:
                if temporary is not None and temporary.exists():
                    temporary.unlink()
            except OSError as cleanup_exc:
                print(f"[01e] visualkit temp cleanup warning: {cleanup_exc}")
        return False

    try:
        result = _sp_vk.run(
            [str(_VK_PYTHON), str(_VK_BRIDGE), str(spec_tmp), str(output)],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode != 0:
            print(f"[01e] visualkit bridge FAILED rc={result.returncode}")
            print(f"  stderr: {result.stderr[:500]}")
            return False
        if output.exists() and output.stat().st_size > 1000:
            print(f"[01e] visualkit OK: {output} ({output.stat().st_size} bytes)")
            return True
        print("[01e] visualkit output empty/missing")
        return False
    except _sp_vk.TimeoutExpired:
        print("[01e] visualkit bridge timed out (300s)")
        return False
    except Exception as exc:
        print(f"[01e] visualkit bridge error: {exc}")
        return False
    finally:
        for temporary in (spec_tmp, source_tmp):
            try:
                if temporary is not None and temporary.exists():
                    temporary.unlink()
            except OSError as exc:
                print(f"[01e] visualkit temp cleanup warning: {exc}")


def render_visualkit_shots(shotlist, output_dir):
    """Render graphic visual specs while leaving other sources to the asset pipeline."""
    for index, shot in enumerate(shotlist, 1):
        if not isinstance(shot, dict):
            continue
        if shot.get("source") != "graphic":
            print(
                f"   [01e-VISUALKIT] Skipping {shot.get('shot_id')}: "
                f"source={shot.get('source')} (will use Pixabay)"
            )
            continue
        spec = shot.get("visual_spec")
        if not isinstance(spec, dict):
            continue

        shot.pop("visual_file", None)
        if not VISUALKIT_AVAILABLE:
            continue
        clip_spec = dict(spec)
        clip_spec.setdefault("duration", shot.get("duration", 8))
        bundle_path = clip_spec.get("bundle_path")
        if isinstance(bundle_path, str) and bundle_path and not Path(bundle_path).is_absolute():
            clip_spec["bundle_path"] = str(output_dir / bundle_path)
        output = output_dir / "visualkit_output" / f"visual_{index:03d}_vk.mp4"
        try:
            ok = render_visualkit_clip(clip_spec, str(output))
        except Exception as exc:
            print(
                f"   [01e-VISUALKIT] ERROR {shot.get('shot_id')}: "
                f"{exc}, continuing"
            )
            continue
        if ok:
            shot["visual_file"] = str(output.resolve())
            print(f"[01e] visualkit OK: {output}")
        else:
            print(
                f"   [01e-VISUALKIT] FAILED {shot.get('shot_id')}, continuing"
            )

# ================================================================
# SETUP
# ================================================================
load_dotenv(os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env")), override=True)

GROQ_KEY = os.getenv("GROQ_API_KEY")
if not GROQ_KEY:
    print("❌ GROQ_API_KEY missing")
    sys.exit(1)

groq = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=GROQ_KEY
)

WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
_slug = os.environ.get("SWC_TOPIC_SLUG")
if not _slug:
    raise SystemExit("[01e] SWC_TOPIC_SLUG env var required (no default)")
TOPIC_SLUG = _slug
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
if not candidates:
    print("❌ DYNAMIC_TOPIC_FOLDER package not found")
    sys.exit(1)

candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("🎨 AI → GRAPHICS CONVERTER v2 (FULL POWER)")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print(f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
print()

# ================================================================
# SUPPORTED TYPES (must match 08b generator)
# ================================================================
SUPPORTED_TYPES = {
    "bar_chart", "big_number", "flow_diagram", "timeline",
    "comparison", "equation", "concept", "document", "logo", "summary"
}

# ================================================================
# LOAD + BACKUP
# ================================================================
with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

# Backup original
backup_file = package_file.with_suffix(".json.v1_backup")
if not backup_file.exists():
    shutil.copy(package_file, backup_file)
    print(f"💾 Backup: {backup_file.name}")
    print()

shotlist = package.get("shotlist", [])
topic = package.get("topic", "Tax loophole documentary")

# ================================================================
# IDENTIFY SHOTS TO PROCESS
# ================================================================
# Process only explicitly graphic shots missing graphic metadata.

ai_shots = [s for s in shotlist if s.get("source") == "ai"]
graphic_shots = [s for s in shotlist if s.get("source") == "graphic"]

# Existing graphics that need enrichment
graphic_needs_work = []
for s in graphic_shots:
    if s.get("graphic_type") == "source_card" or s.get("_repair_forced_source_card") is True:
        print(f"[01e-SOURCECARD-PRESERVE] {s.get('shot_id', '?')}")
        continue
    gtype = s.get("graphic_type", "")
    gdesc = s.get("graphic_description", "")
    is_fallback = gtype == "narration_card" or bool(s.get("_fallback_reason"))
    if is_fallback or gtype not in SUPPORTED_TYPES or not gdesc or len(gdesc) < 20:
        graphic_needs_work.append(s)

to_process = graphic_needs_work

print(f"📊 Shot Analysis:")
print(f"   Total shots: {len(shotlist)}")
print(f"   ├─ AI source: {len(ai_shots)} (left as video)")
print(f"   ├─ Graphic source: {len(graphic_shots)}")
print(f"   │   └─ Needs enrichment: {len(graphic_needs_work)}")
print(f"   └─ Total to process: {len(to_process)}")
print()

if not to_process:
    for shot in graphic_shots:
        if shot.get("graphic_type") == "source_card" or shot.get("_repair_forced_source_card") is True:
            shot["graphic_type"] = "source_card"
            print(f"[01e-SOURCECARD-PRESERVE] {shot.get('shot_id', '?')}")
            continue
        shot.setdefault("renderer", "pil")
        shot.setdefault("font_sizes", {"title": 64, "subtitle": 32, "body": 20})
    render_visualkit_shots(graphic_shots, output_dir)
    tmp_pkg = str(package_file) + ".tmp"
    with open(tmp_pkg, "w", encoding="utf-8") as f:
        json.dump(package, f, indent=2, ensure_ascii=False)
        f.write("\n")
    with open(tmp_pkg, encoding="utf-8") as f:
        json.load(f)
    os.replace(tmp_pkg, str(package_file))
    print("✅ Nothing to process. All graphics already have proper types.")
    print()
    print("📊 Current graphic shots:")
    for s in graphic_shots:
        print(f"   • {s.get('shot_id')} → {s.get('graphic_type')}")
    sys.exit(0)

# ================================================================
# PREVIEW: Current state
# ================================================================
print("=" * 74)
print("📋 PREVIEW — Shots to process")
print("=" * 74)
print()

for i, s in enumerate(to_process, 1):
    shot_id = s.get("shot_id", "?")
    src = s.get("source", "?")
    section = s.get("section", "?")
    metaphor = s.get("visual_metaphor", "n/a")
    ai_prompt = s.get("ai_prompt", "")
    prompt_preview = (ai_prompt[:60] + "...") if ai_prompt else "n/a"

    print(f"[{i}/{len(to_process)}] {shot_id}")
    print(f"   Source: {src} | Section: {section}")
    print(f"   Metaphor: {metaphor}")
    print(f"   AI prompt: {prompt_preview}")
    print()

# ================================================================
# LLM ANALYSIS FUNCTION
# ================================================================
def analyze_with_llm(shots_to_analyze):
    """
    Send all shots to Groq in ONE call.
    Returns dict: shot_id → {graphic_type, graphic_description, reasoning}
    """
    # Build compact shot info
    shot_info = []
    for s in shots_to_analyze:
        shot_info.append({
            "shot_id": s.get("shot_id", ""),
            "visual_metaphor": s.get("visual_metaphor", ""),
            "ai_prompt": s.get("ai_prompt", "")[:300] if s.get("ai_prompt") else "",
            "section": s.get("section", ""),
            "lighting": s.get("lighting", ""),
            "camera_movement": s.get("camera_movement", ""),
            "existing_type": s.get("graphic_type", ""),
            "existing_desc": s.get("graphic_description", "")[:200] if s.get("graphic_description") else ""
        })

    prompt = f"""You are a documentary graphics director for a wealth/finance documentary about a tax strategy.

TASK: For each shot below, choose the BEST graphic_type from the supported list and write a rich, specific description.

SUPPORTED GRAPHIC TYPES:
- "bar_chart": Data comparison with bars (e.g., tax rates by income bracket)
- "big_number": Massive single number/percentage (e.g., $0, 0%, $150B)
- "flow_diagram": Money/ownership flow between entities (e.g., billionaire → trust → shell → asset)
- "timeline": Time-based sequence (e.g., BUY at age 30 → BORROW at 50 → DIE at 90)
- "comparison": Side-by-side comparison (e.g., Worker 37% vs Billionaire 3%)
- "equation": Mathematical formula (e.g., BUY + BORROW + DIE = $0 TAX)
- "concept": Abstract concept (leverage, force, arrows, gears, cycles)
- "document": Legal document with highlighted field ($0 tax field)
- "logo": Brand/channel logo reveal (Sovereign Wealth Corp)
- "summary": Key takeaways list (numbered points)

SHOTS TO ANALYZE ({len(shot_info)} total):
{json.dumps(shot_info, indent=2, ensure_ascii=False)}

RULES:
1. Pick the type that BEST communicates the metaphor visually
2. For "concept" shots about debt/leverage/cycles → use "concept" or "flow_diagram"
3. For tax rate data → use "bar_chart" or "comparison"
4. For wealth accumulation → use "timeline" or "flow_diagram"
5. For document/papers → use "document"
6. For the Buy+Borrow+Die formula → use "equation"
7. Descriptions must be SPECIFIC (mention actual numbers/concepts from metaphor)
8. NEVER use generic "concept visualization" — be specific
9. Keep photographic/AI visual descriptions strictly text-free: never ask for
   words, letters, digits, labels, logos, signage, or pseudo-text on objects.
   Render all legible typography and data only in the structured graphic layer.

Return ONLY this JSON:
{{
  "analyses": [
    {{
      "shot_id": "13_AI_Concept_Debt_Leveraging",
      "graphic_type": "concept",
      "graphic_description": "A small golden weight lifts a massive marble block, with clean upward arrows showing leverage, dramatic chiaroscuro lighting, and no writing or markings",
      "reasoning": "Abstract concept of leverage → best rendered as concept graphic with force/arrow visual"
    }},
    ...
  ]
}}

CRITICAL: Return EXACTLY {len(shot_info)} analyses (one per shot). No abbreviations."""

    # Retry logic
    for attempt in range(1, 4):
        try:
            print(f"   🔄 LLM attempt {attempt}/3...")
            start = time.time()

            usage = log_api_call_from_env("groq", "chat.completions.create")
            if usage.get("warning"):
                print(f"   WARN: Groq daily usage is {usage['calls_today']}/{usage['daily_limit']}")
            response = groq.chat.completions.create(
                model="openai/gpt-oss-120b",
                messages=[
                    {"role": "system", "content": "You return ONLY valid JSON. No markdown. No code fences. No extra text."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.5,
                max_tokens=6000,
                response_format={"type": "json_object"}
            )

            elapsed = time.time() - start
            result = json.loads(response.choices[0].message.content)

            analyses = result.get("analyses", [])
            if not isinstance(analyses, list):
                print(f"   ⚠️  analyses not a list")
                continue

            print(f"   ✅ LLM returned {len(analyses)} analyses ({elapsed:.1f}s)")

            # Convert to dict
            result_dict = {}
            for a in analyses:
                if isinstance(a, dict) and a.get("shot_id"):
                    result_dict[a["shot_id"]] = a

            return result_dict

        except json.JSONDecodeError as e:
            print(f"   ⚠️  JSON error: {str(e)[:100]}")
            time.sleep(3)
        except Exception as e:
            err = str(e)
            print(f"   ⚠️  Error: {err[:120]}")
            if "413" in err:
                print(f"   ⏸️  Request too large — will batch")
                return None
            time.sleep(3)

    return None


# ================================================================
# KEYWORD FALLBACK FUNCTION
# ================================================================
def keyword_fallback(shot):
    """Smart keyword-based fallback if LLM fails."""
    shot_id = shot.get("shot_id", "").lower()
    metaphor = shot.get("visual_metaphor", "").lower()
    ai_prompt = shot.get("ai_prompt", "").lower() if shot.get("ai_prompt") else ""
    section = shot.get("section", "").lower()

    combined = f"{shot_id} {metaphor} {ai_prompt}"

    # Order matters — most specific first
    if any(k in combined for k in ["comparison", "worker vs", "vs billionaire", "side by side"]):
        return "comparison", "Side-by-side comparison of worker vs billionaire tax rates"
    if any(k in combined for k in ["bar chart", "graph", "data", "rate"]):
        return "bar_chart", "Bar chart comparing effective tax rates across income brackets"
    if any(k in combined for k in ["zero", "$0", "big number", "percentage", "percent"]):
        return "big_number", "Large number display showing the stark tax difference"
    if any(k in combined for k in ["flow", "transfer", "money move", "between entities", "structure"]):
        return "flow_diagram", "Money flow diagram: Billionaire → Trust → Shell Co → Assets"
    if any(k in combined for k in ["timeline", "lifetime", "age", "years", "decade"]):
        return "timeline", "Timeline: BUY (age 30) → BORROW (age 50) → DIE (age 90)"
    if any(k in combined for k in ["equation", "formula", "tax strategy", "sum"]):
        return "equation", "BUY + BORROW + DIE = $0 TAX formula"
    if any(k in combined for k in ["document", "paper", "legal", "certificate", "contract"]):
        return "document", "Legal document with highlighted $0 tax field"
    if any(k in combined for k in ["logo", "brand", "corp", "channel"]):
        return "logo", "Sovereign Wealth Corp crown logo reveal"
    if any(k in combined for k in ["summary", "recap", "takeaway", "key points"]):
        return "summary", "Key takeaways list of the tax strategy"
    if any(k in combined for k in ["debt", "leverage", "cycle", "loop", "gear", "force"]):
        return "concept", "Abstract concept: leverage/debt cycle visualization"
    if any(k in combined for k in ["loop", "cycle", "eternal", "endless"]):
        return "concept", "Endless cycle concept: Buy → Borrow → Die loop"

    # Section-based fallback
    if section == "hook":
        return "concept", "Shocking wealth reveal concept visual"
    elif section == "act2":
        return "flow_diagram", "Mechanism flow diagram showing how the system works"
    elif section == "act3":
        return "comparison", "The gap between workers and billionaires"
    elif section == "climax":
        return "big_number", "The staggering final number"
    elif section == "cta":
        return "logo", "Sovereign Wealth Corp branding"

    return "concept", "Abstract wealth concept visualization"


# ================================================================
# PROCESS
# ================================================================
print("=" * 74)
print("🤖 LLM ANALYSIS")
print("=" * 74)
print()
print(f"⏳ Sending {len(to_process)} shots to Groq for intelligent analysis...")
print()

llm_results = analyze_with_llm(to_process)

if llm_results is None:
    print()
    print("⚠️  LLM failed. Using smart keyword fallback for all shots.")
    llm_results = {}
    for s in to_process:
        gtype, gdesc = keyword_fallback(s)
        llm_results[s.get("shot_id")] = {
            "graphic_type": gtype,
            "graphic_description": gdesc,
            "reasoning": "keyword fallback"
        }

# ================================================================
# MERGE RESULTS
# ================================================================
print("=" * 74)
print("🔧 APPLYING CONVERSIONS")
print("=" * 74)
print()

converted = []
fallbacks_used = []
type_corrections = []

for shot in to_process:
    if shot.get("graphic_type") == "source_card" or shot.get("_repair_forced_source_card") is True:
        shot["graphic_type"] = "source_card"
        print(f"[01e-SOURCECARD-PRESERVE] {shot.get('shot_id', '?')}")
        continue
    shot_id = shot.get("shot_id", "?")
    shot_id_lower = shot_id.lower()

    # Get LLM result for this shot
    result = llm_results.get(shot_id)
    if not result:
        # Try to find case-insensitive match
        for k, v in llm_results.items():
            if k.lower() == shot_id_lower:
                result = v
                break

    if not result:
        # No LLM result — use keyword fallback
        gtype, gdesc = keyword_fallback(shot)
        result = {
            "graphic_type": gtype,
            "graphic_description": gdesc,
            "reasoning": "no LLM result → keyword fallback"
        }
        fallbacks_used.append(shot_id)

    gtype = result.get("graphic_type", "concept")
    gdesc = result.get("graphic_description", "")
    reasoning = result.get("reasoning", "")

    # Clip-stage fallbacks render through the existing document visualkit path.
    if shot.get("graphic_type") == "narration_card" or shot.get("_fallback_reason"):
        gtype = "document"
        gdesc = shot.get("graphic_description") or "Narration card fallback for unavailable Pixabay clip"
        reasoning = "Pixabay clip unavailable; rendered as narration card document fallback"

    # Validate type
    if gtype not in SUPPORTED_TYPES:
        old_type = gtype
        gtype, gdesc = keyword_fallback(shot)
        type_corrections.append(f"{shot_id}: {old_type} → {gtype}")
        reasoning += f" (auto-corrected from {old_type})"

    # Apply
    shot["renderer"] = "pil"
    shot["font_sizes"] = shot.get(
        "font_sizes", {"title": 64, "subtitle": 32, "body": 20})
    shot["graphic_type"] = gtype
    shot["graphic_description"] = gdesc
    shot["ai_prompt"] = None
    shot["negative_prompt"] = None
    shot["search_query_pixabay"] = None
    shot["search_query_coverr"] = None
    shot["search_query_pexels"] = None
    shot["search_query_mixkit"] = None

    converted.append({
        "shot_id": shot_id,
        "type": gtype,
        "description": gdesc,
        "reasoning": reasoning
    })

    print(f"✅ {shot_id}")
    print(f"   Type: {gtype}")
    print(f"   Desc: {gdesc[:90]}{'...' if len(gdesc) > 90 else ''}")
    if reasoning:
        print(f"   Why: {reasoning[:80]}")
    print()

for shot in graphic_shots:
        shot.setdefault("renderer", "pil")
        shot.setdefault("font_sizes", {"title": 64, "subtitle": 32, "body": 20})

# ================================================================
# SAVE PACKAGE
# ================================================================
print("=" * 74)
print("💾 SAVING")
print("=" * 74)
print()

render_visualkit_shots(graphic_shots, output_dir)

tmp_pkg = str(package_file) + ".tmp"
with open(tmp_pkg, "w", encoding="utf-8") as f:
    json.dump(package, f, indent=2, ensure_ascii=False)
    f.write("\n")
with open(tmp_pkg, encoding="utf-8") as f:
    json.load(f)
os.replace(tmp_pkg, str(package_file))
print(f"💾 {package_file.name}")

# Update shotlist.txt
with open(output_dir / "shotlist.txt", "w", encoding="utf-8") as f:
    f.write("=" * 74 + "\n")
    f.write("SHOT LIST — AI → Graphics Converted (v2)\n")
    f.write("=" * 74 + "\n\n")
    f.write(f"Total shots: {len(shotlist)}\n\n")

    for shot in shotlist:
        f.write(f"[{shot.get('shot_id', '?')}] {shot.get('section', '?')} — {shot.get('duration', '?')}s\n")
        f.write(f"   Time: {shot.get('timestamp', '?')}\n")
        f.write(f"   Source: {shot.get('source', '?')}\n")

        src = shot.get("source")
        if src in ["pixabay", "coverr", "pexels", "mixkit"]:
            f.write(f"   Pixabay: {shot.get('search_query_pixabay', '?')}\n")
            f.write(f"   Coverr: {shot.get('search_query_coverr', '?')}\n")
            f.write(f"   Pexels: {shot.get('search_query_pexels', '?')}\n")
            f.write(f"   Mixkit: {shot.get('search_query_mixkit', '?')}\n")
        elif src == "graphic":
            f.write(f"   Type: {shot.get('graphic_type', '?')}\n")
            f.write(f"   Description: {shot.get('graphic_description', '?')}\n")
        f.write("\n")

print(f"💾 shotlist.txt")

# Append validation report
val_report = output_dir / "validation_report.txt"
with open(val_report, "a", encoding="utf-8") as f:
    f.write("\n" + "=" * 74 + "\n")
    f.write("AI → GRAPHICS CONVERSION REPORT (v2)\n")
    f.write("=" * 74 + "\n")
    f.write(f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    f.write(f"Shots converted: {len(converted)}\n")
    f.write(f"Fallbacks used: {len(fallbacks_used)}\n")
    f.write(f"Type corrections: {len(type_corrections)}\n\n")
    f.write("Conversions:\n")
    for c in converted:
        f.write(f"  {c['shot_id']}: {c['type']}\n")
        f.write(f"    {c['description'][:120]}\n\n")
    if fallbacks_used:
        f.write(f"Fallback shots: {fallbacks_used}\n")
    if type_corrections:
        f.write(f"Type corrections: {type_corrections}\n")

print(f"💾 validation_report.txt (appended)")

# ================================================================
# FINAL REPORT
# ================================================================
print()
print("=" * 74)
print("📊 FINAL SOURCE BREAKDOWN")
print("=" * 74)
print()

sources = {}
types = {}
for s in shotlist:
    src = s.get("source", "unknown")
    sources[src] = sources.get(src, 0) + 1
    if src == "graphic":
        gt = s.get("graphic_type", "?")
        types[gt] = types.get(gt, 0) + 1

print("Sources:")
for src, count in sorted(sources.items()):
    print(f"   {src}: {count} shots")

if types:
    print()
    print("Graphic types breakdown:")
    for gt, count in sorted(types.items()):
        status = "✅" if gt in SUPPORTED_TYPES else "❌ INVALID"
        print(f"   {status} {gt}: {count}")

# ================================================================
# VALIDATION
# ================================================================
print()
print("=" * 74)
print("✅ VALIDATION")
print("=" * 74)
print()

# Check all graphics have required fields
all_graphics = [s for s in shotlist if s.get("source") == "graphic"]
invalid = []
for s in all_graphics:
    sid = s.get("shot_id", "?")
    gt = s.get("graphic_type", "")
    gd = s.get("graphic_description", "")
    if gt not in SUPPORTED_TYPES:
        invalid.append(f"{sid}: invalid type '{gt}'")
    elif not gd or len(gd) < 10:
        invalid.append(f"{sid}: description too short")

if invalid:
    print("⚠️  Issues:")
    for issue in invalid:
        print(f"   • {issue}")
else:
    print(f"✅ All {len(all_graphics)} graphics have valid types + descriptions")

print()
print(f"🎨 Ready for generation:")
for s in sorted(all_graphics, key=lambda x: x.get("shot_id", "")):
    print(f"   • {s.get('shot_id')} → {s.get('graphic_type')}")

print()
print("=" * 74)
print("🎉 CONVERSION COMPLETE (v2 FULL POWER)")
print("=" * 74)
print()
print(f"🛡️  Fallbacks used: {len(fallbacks_used)}")
if fallbacks_used:
    for f in fallbacks_used[:5]:
        print(f"      {f}")
print(f"🛡️  Type corrections: {len(type_corrections)}")
if type_corrections:
    for c in type_corrections[:5]:
        print(f"      {c}")
print()
print("🚀 Next: Run 08b_generate_graphics_universal.py")
print("   (This will render all graphics as MP4 videos)")
print()
