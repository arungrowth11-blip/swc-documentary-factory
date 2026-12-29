import os
from pathlib import Path

print("--- DEEP FACTORY REVIEW ---")
scripts = Path(r"C:\SWC\scripts")
config = Path(r"C:\SWC\factory\config_video10.yaml")

# 1. Check Fonts (PIL)
try:
    from PIL import ImageFont
    print("[OK] Pillow is installed.")
except:
    print("[ERR] Pillow missing! Run: pip install Pillow")

# 2. Check Hardcoded Paths
bad_paths = ["2026-10-17", "2026-10-18", "BuyBorrowDie", "StepUpBasis"]
for f in scripts.glob("*.py"):
    content = f.read_text(encoding="utf-8")
    for bp in bad_paths:
        if bp in content:
            print(f"[WARN] Old path '{bp}' still found in {f.name}")

# 3. Check API Keys
keys = {"GROQ_API_KEY": "gsk_", "GEMINI_API_KEY": "AQ.", "DEEPSEEK_API_KEY": "sk-"}
env_file = Path(r"C:\SWC\config\.env")
if env_file.exists():
    env_content = env_file.read_text(encoding="utf-8")
    for k, v in keys.items():
        if k not in env_content:
            print(f"[WARN] API Key {k} missing in .env")
        else:
            print(f"[OK] {k} is present.")

# 4. Check 10b_v6_final syntax
import py_compile
try:
    py_compile.compile(str(scripts / "10b_v6_final.py"), doraise=True)
    print("[OK] 10b_v6_final.py syntax is perfect.")
except Exception as e:
    print(f"[ERR] 10b_v6_final.py syntax error: {e}")

# 5. Check config
if config.exists():
    print("[OK] Config file found.")
else:
    print("[ERR] Config missing!")

print("--- REVIEW COMPLETE ---")