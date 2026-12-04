"""
Expand shotlist to 65-70 shots using LLM batch approach.
"""
import os
import json
import time
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv("C:/SWC/config/.env", override=True)

groq = OpenAI(base_url="https://api.groq.com/openai/v1",
              api_key=os.getenv("GROQ_API_KEY"))

WORKING = Path("C:/SWC/working")
candidates = list(WORKING.glob("*DYNAMIC_TOPIC_FOLDER*/documentary_package.json"))
if not candidates:
    print("XX DYNAMIC_TOPIC_FOLDER package not found")
    exit(1)
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[-1]
out_dir = package_file.parent

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

shots = package.get("shotlist", [])
topic = package.get("topic", "Step-Up Basis")
script = package.get("script", {}).get("full_text", "")

print(f"Package: {out_dir.name}")
print(f"Current shots: {len(shots)}")
print(f"Topic: {topic}")
print()

needed = 70 - len(shots)
print(f"Need: {needed} more shots")
print()

if needed <= 0:
    print("OK Already 70+ shots")
    exit(0)

# Send just the existing shot IDs + script preview
existing_ids = [s.get("shot_id", "") for s in shots]

prompt = f"""Generate EXACTLY {needed} NEW shots for this documentary. Topic: {topic}

EXISTING SHOT IDs (DO NOT duplicate):
{json.dumps(existing_ids, indent=2)}

SCRIPT PREVIEW (for context):
{script[:2000]}

REQUIREMENTS:
- EXACTLY {needed} new shots
- Shot IDs must be UNIQUE, not matching any existing ID
- Each shot: 5-6 seconds duration
- Sections: act1, act2, act3, climax (distribute evenly)
- Source breakdown: 65% pixabay (with all 4 search queries), 35% ai (with prompts)
- Add variety: worker shots, billionaire shots, document shots, chart shots, metaphor shots
- MUST include 2 shots with "source card" concept for 50 fix (e.g., "Source: ProPublica 2021" graphic)
- MUST include 2 worker-vs-billionaire contrast shots for 17

Return ONLY this JSON:
{{
  "shotlist_extra": [
    {{
      "shot_id": "01_NewShot_Name",
      "timestamp": "M:SS-M:SS",
      "duration": 5,
      "source": "pixabay",
      "search_query_pixabay": "3-5 words",
      "search_query_coverr": "3-5 words",
      "search_query_pexels": "3-5 words",
      "search_query_mixkit": "3-5 words",
      "ai_prompt": null,
      "negative_prompt": null,
      "section": "act2",
      "camera_movement": "slow push in",
      "lens": "35mm",
      "lighting": "warm",
      "visual_metaphor": "short phrase",
      "backup_asset": "01b_Alt"
    }}
  ]
}}

CRITICAL: Return EXACTLY {needed} shots. No abbreviations."""

print("Calling Groq...")
for attempt in range(1, 4):
    try:
        r = groq.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "You return ONLY valid JSON with single shotlist_extra key. No markdown."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=14000,
            response_format={"type": "json_object"}
        )
        result = json.loads(r.choices[0].message.content)
        extra = result.get("shotlist_extra", [])
        print(f"Got: {len(extra)} shots")

        # Validate uniqueness
        valid_extra = []
        for s in extra:
            sid = s.get("shot_id", "")
            if sid and sid not in existing_ids and isinstance(s, dict):
                valid_extra.append(s)

        if len(valid_extra) > 0:
            shots.extend(valid_extra)
            package["shotlist"] = shots

            with open(package_file, "w", encoding="utf-8") as f:
                json.dump(package, f, indent=2, ensure_ascii=False)

            print(f"OK Added: {len(valid_extra)} shots")
            print(f"Total now: {len(shots)} shots")
            break
    except Exception as e:
        print(f"Attempt {attempt} failed: {str(e)[:120]}")
        time.sleep(3)

# Summary
print()
print("=" * 50)
print(f"Final shotlist: {len(shots)} shots")
sections = {}
for s in shots:
    sec = s.get("section", "?")
    sections[sec] = sections.get(sec, 0) + 1
print("Sections:", sections)
print("=" * 50)
