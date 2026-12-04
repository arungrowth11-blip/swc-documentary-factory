"""
SWC Factory - Free Professional Assets Downloader
Downloads: LUTs, SFX, Fonts (all free, all commercial-OK)
"""
import os
import sys
import zipfile
import shutil
import requests
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = REPO_ROOT / "assets"
LUTS_DIR = ASSETS_DIR / "luts"
SFX_DIR = ASSETS_DIR / "sfx"
FONTS_DIR = ASSETS_DIR / "fonts"

for d in [ASSETS_DIR, LUTS_DIR, SFX_DIR, FONTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)


def download_file(url, dest, desc=""):
    if dest.exists() and dest.stat().st_size > 1000:
        print(f"   [SKIP] {desc or dest.name} (already exists)")
        return True
    print(f"   [DOWN] {desc or dest.name}...")
    try:
        r = requests.get(url, stream=True, timeout=60, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        })
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        size_kb = dest.stat().st_size / 1024
        print(f"          {size_kb:.0f} KB OK")
        return True
    except Exception as e:
        print(f"          FAILED: {str(e)[:80]}")
        if dest.exists():
            dest.unlink()
        return False


# 
# 1. LUTs - Color Grading
# 
def download_luts():
    print("\n=== LUTs (Color Grading) ===")
    print("Source: IWLTBAP (free for commercial use)")

    # IWLTBAP free LUT pack
    luts = [
        ("https://www.dropbox.com/s/9tgqzj8x9gshnbl/Free%20LUT%20Pack.zip?dl=1",
         "iwltbap_free_luts.zip", "IWLTBAP Free LUT Pack (~30 LUTs)"),
    ]

    for url, fname, desc in luts:
        dest = LUTS_DIR / fname
        if download_file(url, dest, desc):
            # Try extracting if zip
            if fname.endswith(".zip"):
                try:
                    with zipfile.ZipFile(dest, "r") as z:
                        # Extract only .cube files
                        count = 0
                        for name in z.namelist():
                            if name.lower().endswith(".cube"):
                                z.extract(name, LUTS_DIR)
                                count += 1
                        print(f"          Extracted {count} LUTs")
                    dest.unlink()  # Remove zip after extract
                except Exception as e:
                    print(f"          Extract failed: {e}")

    # Alternative: create 5 basic LUTs manually (in case download fails)
    print("\n   Creating 5 basic LUTs as fallback...")
    create_basic_luts()


def create_basic_luts():
    """Create 5 essential LUTs as .cube files (safe fallback)."""
    basic_luts = {
        "warm_gold.cube": """TITLE "Warm Gold"
LUT_3D_SIZE 2
0.0 0.0 0.0
0.1 0.05 0.0
0.05 0.0 0.05
0.15 0.05 0.05
0.9 0.85 0.7
1.0 0.9 0.75
0.95 0.85 0.7
1.0 0.95 0.85
""",
        "cool_blue.cube": """TITLE "Cool Blue"
LUT_3D_SIZE 2
0.0 0.0 0.0
0.05 0.05 0.1
0.0 0.05 0.05
0.05 0.05 0.15
0.7 0.8 0.9
0.75 0.85 1.0
0.7 0.8 0.95
0.8 0.9 1.0
""",
        "cinematic_teal.cube": """TITLE "Cinematic Teal"
LUT_3D_SIZE 2
0.0 0.02 0.02
0.08 0.08 0.08
0.05 0.06 0.08
0.15 0.15 0.18
0.65 0.75 0.75
0.75 0.85 0.85
0.7 0.78 0.8
0.85 0.9 0.9
""",
        "moody_dark.cube": """TITLE "Moody Dark"
LUT_3D_SIZE 2
0.0 0.0 0.0
0.05 0.05 0.05
0.03 0.03 0.04
0.1 0.1 0.1
0.55 0.6 0.65
0.65 0.7 0.75
0.6 0.65 0.7
0.75 0.8 0.85
""",
        "vintage_film.cube": """TITLE "Vintage Film"
LUT_3D_SIZE 2
0.02 0.01 0.0
0.08 0.06 0.04
0.06 0.04 0.03
0.15 0.12 0.1
0.7 0.65 0.55
0.8 0.75 0.65
0.75 0.7 0.6
0.88 0.83 0.73
""",
    }

    for name, content in basic_luts.items():
        dest = LUTS_DIR / name
        if dest.exists():
            continue
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"   [OK] {name} created")


# 
# 2. SFX - Sound Effects
# 
def download_sfx():
    print("\n=== SFX (Sound Effects) ===")
    print("Source: Pixabay (free for commercial use)")

    sfx_list = [
        # (url, filename, description)
        ("https://cdn.pixabay.com/download/audio/2022/03/15/audio_1c0e7d0e2b.mp3?filename=whoosh-1.mp3",
         "whoosh_1.mp3", "Whoosh transition 1"),
        ("https://cdn.pixabay.com/download/audio/2021/08/09/audio_9f3c1e2e3d.mp3?filename=whoosh-2.mp3",
         "whoosh_2.mp3", "Whoosh transition 2"),
        ("https://cdn.pixabay.com/download/audio/2022/03/10/audio_2b5e8d2c1f.mp3?filename=impact.mp3",
         "impact_hit.mp3", "Impact hit"),
        ("https://cdn.pixabay.com/download/audio/2022/01/18/audio_2b7a4b0d1c.mp3?filename=riser.mp3",
         "riser.mp3", "Riser buildup"),
        ("https://cdn.pixabay.com/download/audio/2021/11/25/audio_2d5d3e9f1a.mp3?filename=heartbeat.mp3",
         "heartbeat.mp3", "Heartbeat tension"),
        ("https://cdn.pixabay.com/download/audio/2022/02/22/audio_1b3c5f7d2e.mp3?filename=bass-drop.mp3",
         "bass_drop.mp3", "Bass drop"),
    ]

    for url, fname, desc in sfx_list:
        dest = SFX_DIR / fname
        download_file(url, dest, desc)

    print("\n   NOTE: Some SFX downloads may fail (Pixabay URL changes).")
    print("   Download manually from: https://pixabay.com/sound-effects/")
    print(f"   Save to: {SFX_DIR}")


# 
# 3. Fonts - Typography
# 
def download_fonts():
    print("\n=== Fonts (Typography) ===")
    print("Source: Google Fonts (free for commercial use)")

    # Direct TTF URLs from Google Fonts GitHub
    fonts = [
        ("https://github.com/google/fonts/raw/main/ofl/inter/Inter%5Bopsz%2Cwght%5D.ttf",
         "Inter-Variable.ttf", "Inter (modern sans)"),
        ("https://github.com/google/fonts/raw/main/ofl/playfairdisplay/PlayfairDisplay%5Bwght%5D.ttf",
         "PlayfairDisplay-Variable.ttf", "Playfair Display (premium serif)"),
        ("https://github.com/google/fonts/raw/main/ofl/lora/Lora%5Bwght%5D.ttf",
         "Lora-Variable.ttf", "Lora (elegant serif)"),
    ]

    for url, fname, desc in fonts:
        dest = FONTS_DIR / fname
        download_file(url, dest, desc)


# 
# MAIN
# 
def report():
    print("\n" + "=" * 60)
    print("ASSET DOWNLOAD REPORT")
    print("=" * 60)

    luts = list(LUTS_DIR.glob("*.cube"))
    sfx = list(SFX_DIR.glob("*.mp3"))
    fonts = list(FONTS_DIR.glob("*.ttf"))

    print(f"LUTs:  {len(luts)} files in {LUTS_DIR}")
    for f in luts[:10]:
        print(f"   - {f.name}")

    print(f"\nSFX:   {len(sfx)} files in {SFX_DIR}")
    for f in sfx:
        print(f"   - {f.name}")

    print(f"\nFonts: {len(fonts)} files in {FONTS_DIR}")
    for f in fonts:
        print(f"   - {f.name}")

    print("\n" + "=" * 60)
    if len(luts) >= 5 and len(fonts) >= 2:
        print("STATUS: Ready for Phase 2 (assembly upgrade)")
    else:
        print("STATUS: Some assets missing, but fallbacks in place")
        print("   Phase 2 will work with what we have")
    print("=" * 60)


def main():
    print("=" * 60)
    print("SWC FACTORY - FREE PROFESSIONAL ASSETS")
    print("=" * 60)
    print(f"Target: {ASSETS_DIR}")
    print()

    try:
        download_luts()
    except Exception as e:
        print(f"LUT download error: {e}")
        create_basic_luts()

    try:
        download_sfx()
    except Exception as e:
        print(f"SFX download error: {e}")

    try:
        download_fonts()
    except Exception as e:
        print(f"Font download error: {e}")

    report()


if __name__ == "__main__":
    main()
