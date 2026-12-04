"""
Fix Pass 2 package — regenerate shotlist + SEO via split calls.
Preserves good script (1622 words).
"""
import os
import json
import time
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI
from datetime import datetime

load_dotenv("C:/SWC/config/.env", override=True)

groq_client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.getenv("GROQ_API_KEY")
)

WORKING = Path("C:/SWC/working")
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = list(WORKING.glob(f"*{TOPIC_SLUG}*/documentary_package.json"))
candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
package_file = candidates[-1]
output_dir = package_file.parent

print("=" * 74)
print("🔧 FIX PACKAGE v11 — Split Regeneration")
print("=" * 74)
print(f"📁 Package: {output_dir.name}")
print()

with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)

script = package.get("script", {}).get("full_text", "")
script_wc = len(script.split())
current_shots = len(package.get("shotlist", []))

print(f"📄 Current script: {script_wc} words {'✅' if 1400 <= script_wc <= 1650 else '⚠️'}")
print(f"🎬 Current shotlist: {current_shots} shots {'✅' if current_shots >= 60 else '❌ (need 60+)'}")
print()

if script_wc < 1400:
    print("❌ Script too short — need full regen via 01_generate_script.py")
    exit(1)

TOPIC = package.get("topic", "")

# ============================================================
# CALL 1: SHOTLIST ONLY (60-80 shots)
# ============================================================
print("=" * 74)
print("📸 CALL 1: Generate shotlist (65-75 shots)")
print("=" * 74)

script_preview = script[:3000]

shotlist_user = f"""Create EXACTLY 70 shots for this documentary. Not 30. Not 40. SEVENTY.

TOPIC: {TOPIC}

SCRIPT PREVIEW (first 3000 chars):
{script_preview}

REQUIREMENTS:
- Total: EXACTLY 70 shots
- Each shot: 5-6 seconds
- Shot IDs: NN_Category_Detail (e.g. "01_City_Night_Aerial", "35_Worker_Paystub")
- Sections ordered: hook, act1, act2, act3, climax, cta
- Final 3 shots MUST have "section": "cta"

COVERAGE:
- Hook (3-4 shots): Manhattan skyline, newspaper, ticker
- Act 1 (16-18 shots): luxury visuals, worker contrast, paystub, mansion, yacht
- Act 2 (20-22 shots): BUY/BORROW/DIE mechanism, charts, documents, loans, banks
- Act 3 (14-16 shots): worker tax burden, billionaire tax rate, legal docs, IRS
- Climax (6-8 shots): dramatic reveal, numbers, contrast
- CTA (3 shots): subscribe, like, end screen

REQUIRED ELEMENTS:
- AT LEAST 2 shots with worker/employee/salary/paystub keywords
- AT LEAST 2 shots with billionaire/wealthy/executive/mansion keywords
- AT LEAST 1 shot with source="graphic" AND graphic_type="comparison"

SOURCES:
- 65% "pixabay" (with all 4 search queries)
- 25% "ai" (with ai_prompt AND negative_prompt)
- 10% "graphic" (with graphic_type AND graphic_description)

Return valid JSON:
{{
  "shotlist": [
    {{
      "shot_id": "01_City_Night_Aerial",
      "timestamp": "0:00-0:06",
      "duration": 6,
      "source": "pixabay",
      "search_query_pixabay": "manhattan skyline night",
      "search_query_coverr": "city night aerial cinematic",
      "search_query_pexels": "new york skyline night aerial",
      "search_query_mixkit": "business city night",
      "ai_prompt": null,
      "negative_prompt": null,
      "section": "hook",
      "camera_movement": "slow push in",
      "lens": "35mm",
      "lighting": "warm interior vs cool exterior",
      "visual_metaphor": "power of wealth",
      "backup_asset": "01b_City_Timelapse"
    }}
  ]
}}

CRITICAL: Create ALL 70 shots. Do NOT abbreviate. Do NOT use "..." — write every shot completely.
DO NOT return shotlist inside titles. ONLY return the shotlist key."""

print("⏳ Calling Groq (max_tokens=14000)...")
print("   This may take 60-90 seconds for 70 shots")
print()

new_shotlist = []

for attempt in range(1, 4):
    try:
        print(f"   🔄 Attempt {attempt}/3...")
        start = time.time()

        response = groq_client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "You return ONLY valid JSON with a single 'shotlist' key containing an array. No markdown. No explanation. No extra keys."},
                {"role": "user", "content": shotlist_user}
            ],
            temperature=0.6,
            max_tokens=14000,
            response_format={"type": "json_object"}
        )

        elapsed = time.time() - start
        result = json.loads(response.choices[0].message.content)

        # Strict parsing — ONLY accept shotlist key with array
        shots = result.get("shotlist", [])
        if not isinstance(shots, list):
            print(f"      ⚠️  shotlist not a list")
            continue

        # Filter valid shots
        valid_shots = []
        for s in shots:
            if isinstance(s, dict) and s.get("shot_id"):
                valid_shots.append(s)

        print(f"      ✅ Got {len(valid_shots)} valid shots ({elapsed:.1f}s)")

        if len(valid_shots) > len(new_shotlist):
            new_shotlist = valid_shots

        if len(valid_shots) >= 60:
            print(f"      🎯 Target hit! {len(valid_shots)} shots")
            break

    except json.JSONDecodeError as e:
        print(f"      ⚠️  JSON error: {str(e)[:80]}")
        time.sleep(3)
    except Exception as e:
        err = str(e)
        print(f"      ⚠️  Error: {err[:100]}")
        if "413" in err:
            print(f"      ⏸️  Request too large — reducing shot count needed")
            # Reduce ask
            shotlist_user = shotlist_user.replace("EXACTLY 70", "EXACTLY 65")
        time.sleep(3)

print()
if len(new_shotlist) < 60:
    print(f"⚠️  Only {len(new_shotlist)} shots after 3 attempts")
    print("   Will keep what we got + apply fallbacks")
else:
    print(f"✅ Shotlist complete: {len(new_shotlist)} shots")

# ============================================================
# CALL 2: SEO + THUMBNAIL + MUSIC + TITLES
# ============================================================
print()
print("=" * 74)
print("📝 CALL 2: Generate SEO + Thumbnail + Music + Titles")
print("=" * 74)

seo_user = f"""Generate SEO package for this documentary.

TOPIC: {TOPIC}

SCRIPT (first 1500 chars):
{script[:1500]}

Return valid JSON:
{{
  "titles": [
    "How Billionaires Use Debt to Dodge Taxes",
    "The Secret Tax Strategy: Buy, Borrow, Die",
    "Why the Rich Pay Zero Tax Legally"
  ],
  "seo": {{
    "description": "Full 300+ word YouTube description. FIRST LINE = shocking hook text (NO 'Hook:' label). Then 3 paragraphs explaining what viewer learns. Then chapter timestamps. Then 5 hashtags at end.",
    "tags": [
      "buy borrow die", "billionaire tax strategy", "how rich avoid taxes",
      "step up in basis", "margin loans", "wealth management",
      "tax loopholes", "ultra wealthy", "private wealth",
      "capital gains tax", "propublica irs", "warren buffett tax",
      "elon musk tax", "jeff bezos tax", "mark zuckerberg tax"
    ],
    "hashtags": ["#wealth", "#taxes", "#billionaires", "#finance", "#money"],
    "chapters": [
      "0:00 - Introduction",
      "0:15 - Why Billionaires Pay Less Tax Than You",
      "2:30 - How the Buy Borrow Die Strategy Works",
      "6:30 - Why This Is Completely Legal",
      "9:30 - The Real Cost to America",
      "10:30 - What This Means for You"
    ]
  }},
  "thumbnail": {{
    "idea": "Dark cinematic thumbnail, dramatic billionaire silhouette or IRS form showing $0, warm gold accents, deep blacks, high contrast, bold text overlay 'TAX: $0'",
    "text_overlay": "TAX: $0",
    "color_palette": ["black", "gold", "warm white"]
  }},
  "music": {{
    "act1": "dark cello suspense minimal",
    "act2": "cinematic pulse hybrid suspense",
    "act3": "epic minimal orchestra revelation",
    "climax": "deep emotional cinematic silence"
  }},
  "cta": {{
    "text": "If you want to see how the system works behind the next layer of wealth, subscribe to Sovereign Wealth Corp.",
    "visual": "End screen with channel logo and subscribe button"
  }}
}}

CRITICAL:
- EXACTLY 15 tags
- EXACTLY 5 hashtags
- 6 chapters with keyword-rich names (NOT "The Machine", "The Illusion")
- thumbnail.text_overlay = 2-5 words
- ALL 4 music fields populated
- Description starts with hook text (no label)
- ONLY return the keys shown. Do NOT include "shotlist" in this response."""

print("⏳ Calling Groq...")

seo_result = None
for attempt in range(1, 3):
    try:
        print(f"   🔄 Attempt {attempt}/2...")
        response = groq_client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "You return ONLY valid JSON. No markdown. No code fences. No extra keys."},
                {"role": "user", "content": seo_user}
            ],
            temperature=0.5,
            max_tokens=4000,
            response_format={"type": "json_object"}
        )

        result = json.loads(response.choices[0].message.content)

        # Validate no shotlist contamination
        if "shotlist" in result and isinstance(result["shotlist"], list):
            print(f"   ⚠️  shotlist contaminated titles — re-cleaning")
            del result["shotlist"]

        # Check titles
        titles = result.get("titles", [])
        if isinstance(titles, list) and len(titles) >= 3:
            # Filter only string titles under 80 chars
            clean_titles = [t for t in titles if isinstance(t, str) and 20 <= len(t) <= 80]
            if len(clean_titles) >= 3:
                result["titles"] = clean_titles[:3]
                seo_result = result
                print(f"   ✅ SEO received: {len(clean_titles)} valid titles")
                break
            else:
                print(f"   ⚠️  Titles invalid: {titles[:3]}")
        else:
            print(f"   ⚠️  Titles missing or malformed")
    except Exception as e:
        print(f"   ⚠️  {str(e)[:100]}")
        time.sleep(3)

# ============================================================
# MERGE
# ============================================================
print()
print("=" * 74)
print("💾 Merging")
print("=" * 74)

# Replace shotlist
if new_shotlist and len(new_shotlist) >= 3:
    package["shotlist"] = new_shotlist
    print(f"✅ Shotlist replaced: {len(new_shotlist)} shots")

# Merge SEO
if seo_result:
    if seo_result.get("titles"):
        package["titles"] = seo_result["titles"]
        print(f"✅ Titles: {seo_result['titles']}")
    if seo_result.get("seo"):
        package["seo"] = seo_result["seo"]
        print(f"✅ SEO applied")
    if seo_result.get("thumbnail"):
        package["thumbnail"] = seo_result["thumbnail"]
        print(f"✅ Thumbnail: {seo_result['thumbnail'].get('text_overlay', '?')}")
    if seo_result.get("music"):
        package["music"] = seo_result["music"]
        print(f"✅ Music config")
    if seo_result.get("cta"):
        package["cta"] = seo_result["cta"]

# ============================================================
# ENSURE CTA SHOTS
# ============================================================
shots = package.get("shotlist", [])
cta_shots = [s for s in shots if s.get("section") == "cta"]

if len(cta_shots) < 3:
    print(f"\n⚠️  Only {len(cta_shots)} CTA shots — adding fallbacks")
    max_num = 0
    for s in shots:
        try:
            n = int(str(s.get("shot_id", "0")).split("_")[0])
            if n > max_num:
                max_num = n
        except (AttributeError, IndexError, TypeError, ValueError) as exc:
            print(f"   ⚠️  Skipping malformed shot identifier: {exc}")

    cta_defaults = [
        {"graphic_type": "logo", "graphic_description": "Channel logo reveal"},
        {"graphic_type": "summary", "graphic_description": "Subscribe call-to-action"},
        {"graphic_type": "logo", "graphic_description": "End screen with buttons"},
    ]

    needed = 3 - len(cta_shots)
    for i in range(needed):
        default = cta_defaults[i]
        new_cta = {
            "shot_id": f"{max_num+1+i}_CTA_{i+1}",
            "timestamp": f"10:{30+i*6:02d}-10:{36+i*6:02d}",
            "duration": 6,
            "source": "graphic",
            "graphic_type": default["graphic_type"],
            "graphic_description": default["graphic_description"],
            "section": "cta",
            "camera_movement": "static",
            "lens": "n/a",
            "lighting": "n/a",
            "visual_metaphor": "call to action",
            "search_query_pixabay": None,
            "search_query_coverr": None,
            "search_query_pexels": None,
            "search_query_mixkit": None,
            "ai_prompt": None,
            "negative_prompt": None,
            "backup_asset": None,
        }
        package["shotlist"].append(new_cta)
        print(f"   ✅ Added: {new_cta['shot_id']}")

# ============================================================
# FINAL VALIDATION
# ============================================================
print()
print("=" * 74)
print("📊 FINAL STATE")
print("=" * 74)

final_shots = package.get("shotlist", [])
final_cta = [s for s in final_shots if s.get("section") == "cta"]
final_seo = package.get("seo", {})

print(f"   Script words: {script_wc} {'✅' if 1400 <= script_wc <= 1650 else '⚠️'}")
print(f"   Total shots: {len(final_shots)} {'✅' if 60 <= len(final_shots) <= 90 else '⚠️'}")
print(f"   CTA shots: {len(final_cta)} {'✅' if len(final_cta) >= 3 else '⚠️'}")
print(f"   Titles: {len(package.get('titles', []))} {'✅' if len(package.get('titles', [])) >= 3 else '⚠️'}")
print(f"   Tags: {len(final_seo.get('tags', []))} {'✅' if len(final_seo.get('tags', [])) >= 15 else '⚠️'}")
print(f"   Hashtags: {len(final_seo.get('hashtags', []))} {'✅' if len(final_seo.get('hashtags', [])) >= 5 else '⚠️'}")
print(f"   Chapters: {len(final_seo.get('chapters', []))} {'✅' if len(final_seo.get('chapters', [])) >= 6 else '⚠️'}")
print(f"   Thumbnail: {package.get('thumbnail', {}).get('text_overlay', '❌')}")

# Check §17
shot_text = " ".join(
    str(s.get("search_query_pixabay", "")) + " " +
    str(s.get("graphic_description", "")) + " " +
    str(s.get("visual_metaphor", ""))
    for s in final_shots
).lower()
has_worker = any(k in shot_text for k in ["worker", "employee", "salary", "paystub", "payroll"])
has_billionaire = any(k in shot_text for k in ["billionaire", "wealthy", "mansion", "executive"])
has_comparison = any(s.get("graphic_type") == "comparison" for s in final_shots)
print(f"   §17 Contrast: {'✅' if (has_worker and has_billionaire) or has_comparison else '⚠️'}")

# Save
with open(package_file, "w", encoding="utf-8") as f:
    json.dump(package, f, indent=2, ensure_ascii=False)

print()
print("✅ Saved: documentary_package.json")
print()
print("=" * 74)
print("🎉 FIX COMPLETE")
print("=" * 74)
print()
print("🚀 Next: Run 01e_convert_ai_to_graphics.py")
print()