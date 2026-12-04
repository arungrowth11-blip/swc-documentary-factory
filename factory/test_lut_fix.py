"""
Diagnose LUT issue - try forward slashes and proper size.
"""
import subprocess
from pathlib import Path

LUT = Path("C:/SWC/assets/luts/warm_gold.cube")
OUT = Path("C:/SWC/assets/test_lut.jpg")

# Show file content first 5 lines
print("LUT file (first 5 lines):")
with open(LUT, "r") as f:
    for i, line in enumerate(f):
        if i >= 5:
            break
        print(f"  {line.rstrip()}")
print()

# Test 1: forward slashes, no quotes
print("Test 1: forward slashes")
fwd = str(LUT).replace("\\", "/")
cmd = [
    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
    "-f", "lavfi", "-i", "color=c=gray:s=480x270:d=1",
    "-vf", f"lut3d={fwd}",
    "-frames:v", "1", str(OUT)
]
r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
print(f"  Return: {r.returncode}")
if r.returncode != 0:
    print(f"  Error: {r.stderr[-200:]}")
else:
    print(f"  OK: {OUT.name} created")
    OUT.unlink()

print()

# Test 2: file= prefix
print("Test 2: file= prefix")
cmd = [
    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
    "-f", "lavfi", "-i", "color=c=gray:s=480x270:d=1",
    "-vf", f"lut3d=file={fwd}",
    "-frames:v", "1", str(OUT)
]
r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
print(f"  Return: {r.returncode}")
if r.returncode != 0:
    print(f"  Error: {r.stderr[-200:]}")
else:
    print(f"  OK: {OUT.name} created")
    OUT.unlink()
