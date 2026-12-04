"""
SWC Factory - SFX Generator (FFmpeg local)
Generates 5 basic sound effects. No downloads needed.
"""
import subprocess
from pathlib import Path

SFX_DIR = Path("C:/SWC/assets/sfx")
SFX_DIR.mkdir(parents=True, exist_ok=True)

print("=" * 60)
print("SFX GENERATOR (FFmpeg)")
print("=" * 60)

SFX = [
    ("whoosh.mp3", "anoisesrc=d=1.0:c=white:a=0.3",
     "highpass=f=800,lowpass=f=6000,afade=t=in:st=0:d=0.1,afade=t=out:st=0.8:d=0.2,volume=1.5",
     "Whoosh transition"),
    ("impact.mp3", "anoisesrc=d=0.4:c=white:a=0.8",
     "lowpass=f=400,afade=t=out:st=0:d=0.4,volume=2.0",
     "Impact hit"),
    ("riser.mp3", "anoisesrc=d=2.0:c=white:a=0.3",
     "highpass=f=300,lowpass=f=5000,afade=t=in:st=0:d=1.8,afade=t=out:st=1.8:d=0.2,volume=1.8",
     "Riser buildup"),
    ("heartbeat.mp3", "sine=f=65:d=2.5",
     "tremolo=f=2.2:d=0.7,volume=1.2,afade=t=in:st=0:d=0.1,afade=t=out:st=2.3:d=0.2",
     "Heartbeat tension"),
    ("bass_drop.mp3", "sine=f=50:d=1.2",
     "afade=t=out:st=0.3:d=0.9,volume=1.8",
     "Bass drop"),
]

success = 0
for name, src, filt, desc in SFX:
    dest = SFX_DIR / name
    if dest.exists() and dest.stat().st_size > 500:
        print(f"   [SKIP] {name} (exists)")
        success += 1
        continue

    print(f"   [GEN]  {desc} -> {name}")
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", src,
        "-af", filt,
        "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100",
        str(dest)
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode == 0 and dest.exists():
        size_kb = dest.stat().st_size / 1024
        print(f"          OK ({size_kb:.0f} KB)")
        success += 1
    else:
        print(f"          FAILED: {r.stderr[-150:]}")

print()
print("=" * 60)
print(f"Generated: {success}/{len(SFX)} SFX files")
print(f"Location: {SFX_DIR}")
print("=" * 60)
for f in sorted(SFX_DIR.glob("*.mp3")):
    print(f"   - {f.name} ({f.stat().st_size/1024:.0f} KB)")
