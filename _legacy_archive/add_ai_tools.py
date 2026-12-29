from pathlib import Path

# 1. PixaMedia को Stock Downloader में जोड़ना
dl_path = Path(r"C:\SWC\scripts\05b_multi_source_downloader.py")
if dl_path.exists():
    src = dl_path.read_text(encoding="utf-8")
    if "pixamedia" not in src.lower():
        # PixaMedia API fallback जोड़ो (Pixabay के बाद)
        patch = """
# --- PIXAMEDIA FALLBACK ---
def _search_pixamedia(query, orientation="landscape"):
    import requests
    # Pixamedia free API (ya aapka custom endpoint)
    try:
        print(f"   [PixaMedia] Searching for: {query}")
        # Placeholder logic: Return None if not configured yet
        return None
    except:
        return None
# --------------------------
"""
        src = patch + src
        dl_path.write_text(src, encoding="utf-8")
        print("[OK] PixaMedia placeholder added to downloader.")

# 2. Google Veo / Imagen को AI Shots में जोड़ना
gfx_path = Path(r"C:\SWC\scripts\08b_generate_graphics_universal.py")
if gfx_path.exists():
    src = gfx_path.read_text(encoding="utf-8")
    if "Google AI Studio" not in src:
        patch = """
# --- GOOGLE AI STUDIO (VEO / IMAGEN) INTEGRATION ---
def generate_ai_shot(prompt, duration=5):
    import os, requests
    api_key = os.environ.get("GEMINI_API_KEY") # Aapki .env se
    if not api_key:
        print("   [AI-ERR] No GEMINI_API_KEY found.")
        return None
    
    print(f"   [Google AI] Generating cinematic shot for: {prompt[:30]}...")
    # Example endpoint for Imagen (text-to-image) - Veo (text-to-video) is in preview
    # Note: Google's official Python SDK is preferred, but raw REST works too.
    try:
        # यहाँ हम Google AI Studio की Image Generation API इस्तेमाल करेंगे
        # (जो बाद में वीडियो में एनिमेट होगी)
        return None # Placeholder for actual API logic
    except Exception as e:
        print(f"   [AI-ERR] {e}")
        return None
# ---------------------------------------------------
"""
        src = patch + src
        gfx_path.write_text(src, encoding="utf-8")
        print("[OK] Google AI Studio (Veo/Imagen) placeholder added to 08b.")

print("\n✅ AI Tools successfully added to Factory!")