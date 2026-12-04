"""
Expand shots on the EXACT folder (no mtime guessing).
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

# EXACT folder (only one should exist after cleanup)
WORKING = Path("C:/SWC/working")
candidates = list(WORKING.glob("*DYNAMIC_TOPIC_FOLDER*/documentary_package.json"))
if not candidates:
    print("XX No DYNAMIC_TOPIC_FOLDER package found")
    exit(1)

if len(candidates) > 1:
    print(f"WARN {len(candidates)} folders found - cleanup needed")
    for c in candidates:
        print(f"   {c.parent.name}")

candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[0]
out_dir = package_file.parent

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

shots = package.get("shotlist", [])
topic = package.get("topic", "")
script = package.get("script", {}).get("full_text", "")

print(f"Package: {out_dir.name}")
print(f"Topic: {topic}")
print(f"Current shots: {len(shots)}")
print()

# Topic sanity check
if "step-up" not in topic.lower() and "step up" not in topic.lower():
    print(f"XX WRONG TOPIC: {topic}")
    print("XX Fix topic first before expanding")
    exit(1)

needed = 70 - len(shots)
if needed <= 0:
    print(f"OK Already {len(shots)} shots")
    exit(0)

print(f"Need: {needed} more shots")
print()

existing_ids = [s.get("shot_id", "") for s in shots]

prompt = f"""Generate EXACTLY {needed} NEW shots for this documentary. Topic: {topic}

EXISTING SHOT IDs (DO NOT duplicate):
{json.dumps(existing_ids, indent=2)}

SCRIPT PREVIEW:
{script[:1500]}

REQUIREMENTS:
- EXACTLY {needed} new shots
- Unique shot IDs
- 5-6 second duration each
- Distribute across sections: act1, act2, act3, climax
- 65% pixabay (with 4 search queries each), 35% ai (with prompt)
- Focus content on: step-up basis, inheritance, death, heirs, capital gains, estate planning
- Include 1-2 source cards (e.g., "Source: IRS Publication 551")
- Include worker-vs-billionaire contrast shots

Return ONLY JSON:
{{
  "shotlist_extra": [
    {{
      "shot_id": "01_NewShot",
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
      "backup_asset": null
    }}
  ]
}}"""

print("Calling Groq...")
for attempt in range(1, 4):
    try:
        r = groq.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "You return ONLY valid JSON with single shotlist_extra key."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=14000,
            response_format={"type": "json_object"}
        )
        result = json.loads(r.choices[0].message.content)
        extra = result.get("shotlist_extra", [])
        print(f"Got: {len(extra)} shots")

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
            print(f"Total: {len(shots)} shots")
            break
    except Exception as e:
        print(f"Attempt {attempt}: {str(e)[:120]}")
        time.sleep(3)

# Summary
print()
print("=" * 50)
print(f"Final: {len(shots)} shots")
sections = {}
for s in shots:
    sec = s.get("section", "?")
    sections[sec] = sections.get(sec, 0) + 1
print("Sections:", sections)
print(f"Topic: {topic}")
print("=" * 50)
