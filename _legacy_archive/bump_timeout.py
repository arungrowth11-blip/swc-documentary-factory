from pathlib import Path
p = Path(r"C:\SWC\factory\config_video3.yaml")
t = p.read_text(encoding="utf-8")
# Change stage 1 timeout 900 → 1800
if "900" in t:
    t = t.replace("900", "1800", 1)  # first occurrence likely stage 1
    p.write_text(t, encoding="utf-8")
    print("[OK] Timeout 900 -> 1800")
else:
    print("[SKIP] 900 not found")
    # Show timeouts
    import re
    for m in re.finditer(r'(\w+).{0,20}(\d+)', t):
        if m.group(1) in ["timeout", "script"]:
            print(f"  {m.group(0)}")