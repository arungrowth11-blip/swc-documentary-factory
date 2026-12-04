"""
Auto-generate YouTube Shorts metadata (title + description).
Reads package + shorts SRT, writes per-short .txt files.
"""
import json
import re
import sys
import os
from pathlib import Path

WORKING = Path(r"C:/SWC/working")
MAIN_VIDEO_URL = os.environ.get("SWC_MAIN_VIDEO_URL", "https://youtu.be/AIqZLNkttMg")
CHANNEL = "@sovereignwealthcorp"


def find_latest():
    candidates = sorted(
        [d for d in WORKING.glob("2026-*") if d.is_dir()],
        key=lambda d: d.stat().st_mtime, reverse=True,
    )
    for d in candidates:
        if (d / "documentary_package.json").exists():
            return d
    return None


def build_titles(pkg, short_num):
    """Return 3 title options for each short — content-aware."""
    # Section-based defaults (based on TrustLoophole content)
    sets = {
        1: [
            "Billionaires Pay $0 Tax. It's 100% Legal.",
            "The 25 Richest Americans Pay Less Than You",
            "How a Billionaire Owes the IRS Nothing",
        ],
        2: [
            "The Trust Loophole the IRS Can't Touch",
            "How $1 Trillion Vanishes From the Taxable Estate",
            "The Paper Trail Behind Billionaire Tax Havens",
        ],
        3: [
            "The Law Wasn't Broken. It Was Written This Way.",
            "Why the System Is Working As Designed",
            "Nobody Says This About Billionaire Taxes",
        ],
    }
    return sets.get(short_num, sets[1])


def build_description(pkg, short_num):
    """Section-based descriptions with main video link."""
    templates = {
        1: (
            "America's 25 richest billionaires pay a lower effective tax rate "
            "than their own secretaries — and every dollar of it is legal. "
            "Here's the loophole.\n\n"
            f"🎬 Full documentary: {MAIN_VIDEO_URL}\n\n"
            "Sovereign Wealth Corp — new documentary every week.\n"
            f"👉 {CHANNEL}"
        ),
        2: (
            "Trillions of dollars sit in legal structures the IRS cannot touch. "
            "This is the paper trail that hides it.\n\n"
            f"🎬 Full documentary: {MAIN_VIDEO_URL}\n\n"
            "Sovereign Wealth Corp — new documentary every week.\n"
            f"👉 {CHANNEL}"
        ),
        3: (
            "The law didn't fail. It was written this way. "
            "That's the part nobody says out loud.\n\n"
            f"🎬 Full documentary: {MAIN_VIDEO_URL}\n\n"
            "Sovereign Wealth Corp — new documentary every week.\n"
            f"👉 {CHANNEL}"
        ),
    }
    return templates.get(short_num, templates[1])


def main():
    folder = find_latest()
    if not folder:
        print("No working folder with documentary_package.json found")
        return 1

    pkg = json.loads((folder / "documentary_package.json").read_text(encoding="utf-8"))
    shorts_dir = folder / "shorts"

    if not shorts_dir.exists():
        print(f"shorts/ folder not found: {shorts_dir}")
        return 1

    shorts = sorted(shorts_dir.glob("short*.mp4"))
    if not shorts:
        print("No shorts found")
        return 1

    print(f"Folder: {folder.name}")
    print(f"Main video URL: {MAIN_VIDEO_URL}")
    print(f"Shorts found: {len(shorts)}")
    print()

    combined = []
    combined.append("=" * 70)
    combined.append(f"SHORTS METADATA — {folder.name}")
    combined.append("=" * 70)
    combined.append("")
    combined.append(f"Main video:  {MAIN_VIDEO_URL}")
    combined.append(f"Channel:     {CHANNEL}")
    combined.append(f"Total shorts: {len(shorts)}")
    combined.append("")
    combined.append("IMPORTANT: Main video must be PUBLIC before uploading shorts,")
    combined.append("           otherwise the description link will 404.")
    combined.append("")

    for i, short_path in enumerate(shorts, 1):
        srt_path = short_path.with_suffix(".srt")
        size_mb = round(short_path.stat().st_size / (1024 * 1024), 1)
        titles = build_titles(pkg, i)
        desc = build_description(pkg, i)

        # Per-short file
        individual = shorts_dir / f"short{i}_meta.txt"
        content = (
            "=" * 70 + "\n"
            f"SHORT {i} — {short_path.name}\n"
            "=" * 70 + "\n\n"
            f"File:       {short_path.name} ({size_mb} MB)\n"
            f"Sidecar SRT: {srt_path.name if srt_path.exists() else 'MISSING'}\n\n"
            "------------------------------------------------------------------\n"
            "TITLE (pick one — copy into YouTube):\n"
            "------------------------------------------------------------------\n"
        )
        for j, t in enumerate(titles, 1):
            content += f"  {j}. {t}\n"
        content += f"\n  RECOMMENDED: {titles[0]}\n\n"
        content += (
            "------------------------------------------------------------------\n"
            "DESCRIPTION (copy-paste):\n"
            "------------------------------------------------------------------\n"
            f"{desc}\n\n"
            "------------------------------------------------------------------\n"
            "HASHTAGS (append to title or description):\n"
            "------------------------------------------------------------------\n"
            "#Shorts #trusts #taxes #billionaires #documentary\n\n"
            "------------------------------------------------------------------\n"
            "MAIN VIDEO LINK:\n"
            "------------------------------------------------------------------\n"
            f"{MAIN_VIDEO_URL}\n"
        )
        individual.write_text(content, encoding="utf-8")
        print(f"OK  {individual.name}  ({short_path.name})")

        # Add to combined
        combined.append("-" * 70)
        combined.append(f"SHORT {i}: {short_path.name} ({size_mb} MB)")
        combined.append("-" * 70)
        combined.append(f"TITLE:       {titles[0]}")
        combined.append(f"ALT 2:       {titles[1]}")
        combined.append(f"ALT 3:       {titles[2]}")
        combined.append("")
        combined.append("DESCRIPTION:")
        combined.append(desc)
        combined.append("")
        combined.append("Hashtags: #Shorts #trusts #taxes #billionaires #documentary")
        combined.append("")

    combined_path = folder / "shorts_meta.txt"
    combined_path.write_text("\n".join(combined), encoding="utf-8")
    print(f"OK  shorts_meta.txt (combined)")
    print()
    print(f"Location: {shorts_dir}")
    print()
    print("Next steps:")
    print("  1. Make main video PUBLIC in YouTube Studio")
    print("  2. Open short1_meta.txt → copy title + description")
    print("  3. YouTube Studio → Create → Upload Short → paste")
    print("  4. Repeat for short2, short3")
    return 0


if __name__ == "__main__":
    sys.exit(main())