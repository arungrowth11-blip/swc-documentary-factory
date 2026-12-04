"""
Clean corrupt bytes from config_video2.yaml.
"""
from pathlib import Path

CFG = Path("C:/SWC/factory/config_video2.yaml")

print("=" * 60)
print("CLEAN config_video2.yaml")
print("=" * 60)

if not CFG.exists():
    print(f"XX Not found: {CFG}")
    exit(1)

with open(CFG, "rb") as f:
    raw = f.read()

print(f"Original: {len(raw)} bytes")

# Strip all problematic control/corrupt bytes
for byte in [b"\xcd", b"\x15", b"\x1a", b"\x1A", b"\x00"]:
    count = raw.count(byte)
    if count > 0:
        raw = raw.replace(byte, b"")
        print(f"  Stripped {count} x 0x{byte.hex()}")

# Try decode
try:
    content = raw.decode("utf-8")
    print("Decode: OK")
except UnicodeDecodeError as e:
    print(f"UTF-8 fail at {e.start}: byte {raw[e.start]:02x}")
    content = raw.decode("utf-8", errors="replace")
    print("Decode: latin-1/replace fallback")

# Write clean UTF-8
with open(CFG, "w", encoding="utf-8", newline="\n") as f:
    f.write(content)

print(f"Cleaned: {len(content)} chars")

# Verify with yaml
import yaml
try:
    c = yaml.safe_load(open(CFG, encoding="utf-8"))
    print("OK YAML valid")
    print(f"  Topic: {c['video']['topic']}")
    print(f"  Slug: {c['video']['topic_slug']}")
except Exception as e:
    print(f"XX YAML invalid: {e}")
    exit(1)
