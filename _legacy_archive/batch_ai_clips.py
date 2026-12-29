# %% [markdown]
# # SWC Batch AI Clip Generator
# Generates all AI clips using Wan 2.1 T2V 1.3B on Kaggle T4 GPU
# Runtime: ~3-5 minutes per clip

# %% [markdown]
# ## Cell 1: Install Dependencies

# %%
print("📦 Installing dependencies...")
print("⏱️  This takes 3-5 minutes\n")

!pip install -q diffusers==0.35.0 transformers==4.48.0 accelerate
!pip install -q imageio[ffmpeg] safetensors sentencepiece protobuf

print("\n✅ Dependencies installed!")

# %% [markdown]
# ## Cell 2: Load AI Prompts

# %%
import json

# 18 AI prompts embedded directly
AI_PROMPTS = [
    {"shot_id": "02_Globe_Rotation", "prompt": "Photorealistic cinematic shot, rotating glass globe on polished mahogany table, subtle reflective lighting, 50mm lens, shallow depth of field, warm library atmosphere, golden hour light through windows, luxury study setting, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "04_Billionaire_Suitcase", "prompt": "Photorealistic luxury documentary, close-up of an open leather suitcase filled with golden certificates and legal documents, dramatic overhead lighting, dark walnut desk, 85mm lens, shallow depth of field, restrained black and gold palette, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "06_Trust_Document_Closeup", "prompt": "Photorealistic documentary, overhead shot of a sealed trust deed on dark walnut desk, candlelight flicker, warm amber lighting, 100mm macro lens, extremely shallow depth of field, legal documents, elegant handwriting, cinematic", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "08_Financial_Flow_Animation", "prompt": "Abstract cinematic animation, golden particles flowing through dark space, representing wealth movement through financial system, slow motion, volumetric lighting, deep navy blue and gold palette, luxury documentary style", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "10_Offshore_Bank_Facade", "prompt": "Photorealistic cinematic shot, imposing Swiss bank building facade at dawn, marble columns, fog rolling in, slow dolly push, wide angle 24mm lens, cool blue tones with warm accent lighting, mysterious atmosphere, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "11_Ownership_Documents", "prompt": "Photorealistic luxury documentary cinematography, overhead shot of scattered legal documents and equity certificates on dark marble desk, slow push-in, fifty millimeter lens, shallow depth of field, dim luxury study lighting with warm practical lamp, restrained black and gold palette, subtle film grain, cinematic composition", "negative": "cartoon, plastic skin, fake text, watermarks, bloom, oversaturation, cheap stock look"},
    {"shot_id": "13_Crypto_Wallet_Visual", "prompt": "Photorealistic cinematic shot, dark room with glowing cryptocurrency wallet hologram floating above marble table, blue and gold light, slow camera arc, 35mm lens, shallow depth of field, futuristic yet elegant, luxury documentary style", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "15_Tax_Law_Book_Stack", "prompt": "Photorealistic documentary, stack of leather-bound tax law books on dark mahogany desk, warm library lighting, camera slowly pushes in, 50mm lens, shallow depth of field, elegant atmosphere, golden warm tones, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "18_Secret_Meeting_Room", "prompt": "Photorealistic cinematic, dark luxurious boardroom with floor-to-ceiling windows overlooking Manhattan night skyline, empty chairs around marble table, slow dolly across room, 24mm lens, cool blue exterior light vs warm interior, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "21_Montage_Wealth_Tax_Scenes", "prompt": "Cinematic montage of luxury wealth imagery, private jet wing over clouds, gold bars glinting, stock ticker, dark yacht at night, all in a single flowing movement, cinematic transition, luxury documentary style", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "23_Footage_Sovereign_Logo", "prompt": "Cinematic abstract shot, golden particles converging into a crown emblem on dark obsidian surface, slow motion, volumetric light, elegant luxury brand animation, deep black and gold palette", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "25_Bank_Transfer_Animation", "prompt": "Abstract cinematic animation, glowing lines representing money transfers flowing between continents on dark globe, blue and gold light trails, slow rotation, luxury documentary style", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "27_Tax_Auditor_Desk", "prompt": "Photorealistic documentary, dimly lit tax auditor desk with stacks of paperwork, single pendant light, slow push in from behind, 35mm lens, warm tungsten lighting, moody atmosphere, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "31_Animated_Tax_Savings_Calculator", "prompt": "Abstract cinematic animation, numbers and percentages flowing elegantly on dark background, gold digits, slow rotation, luxury finance visualization, deep black and gold palette", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "34_Golden_Foil_Effect", "prompt": "Cinematic macro shot, golden foil texture rippling in slow motion, light glinting off metallic surface, extreme close-up, 100mm macro lens, shallow depth of field, luxurious texture, deep shadows and bright highlights", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "37_Final_Logo_Reveal", "prompt": "Cinematic reveal, sovereign crown emblem emerging from darkness on black obsidian surface, golden light rays, slow push in, 50mm lens, dramatic lighting, luxury brand reveal, deep black and gold palette", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "39_Slow_Motion_Coin_Fall", "prompt": "Cinematic slow motion, gold coins falling and cascading in front of dark background, warm glinting light, high speed camera look, 100mm lens, shallow depth of field, luxurious wealth imagery, deep shadows", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
    {"shot_id": "40_Summary_Animation", "prompt": "Cinematic abstract animation, elegant golden lines forming complex network pattern on dark background, slow reveal, luxury finance visualization, deep navy and gold palette, volumetric lighting, cinematic composition", "negative": "cartoon, plastic, artificial, blurry, low quality, distorted"},
]

print(f"✅ Loaded {len(AI_PROMPTS)} AI prompts")
print(f"📊 Total clips to generate: {len(AI_PROMPTS)}")

# %% [markdown]
# ## Cell 3: Load Wan 2.1 Model

# %%
import torch
import time
import os
from diffusers import WanPipeline
from diffusers.utils import export_to_video

print("🎬 Loading Wan 2.1 T2V 1.3B model...")
print("⏱️  First-time download: 2-3 minutes\n")

pipe = WanPipeline.from_pretrained(
    "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
    torch_dtype=torch.bfloat16
)

pipe.enable_model_cpu_offload()

print("✅ Model loaded!")
print(f"💾 GPU memory: {torch.cuda.get_device_properties(0).total_memory / 1e9:.1f} GB")

# %% [markdown]
# ## Cell 4: Batch Generate All Clips

# %%
OUTPUT_DIR = "/kaggle/working/ai_clips"
os.makedirs(OUTPUT_DIR, exist_ok=True)

print(f"\n🎬 Starting batch generation")
print(f"📁 Output: {OUTPUT_DIR}")
print(f"📊 Total: {len(AI_PROMPTS)} clips")
print(f"⏱️  Estimated: {len(AI_PROMPTS) * 4} minutes")
print("=" * 70)

batch_start = time.time()
success = 0
failed = 0
failed_ids = []

for i, item in enumerate(AI_PROMPTS, 1):
    shot_id = item["shot_id"]
    prompt = item["prompt"]
    negative = item.get("negative", "")

    print(f"\n[{i}/{len(AI_PROMPTS)}] {shot_id}")
    print(f"   ⏳ Generating...")

    clip_start = time.time()

    try:
        video = pipe(
            prompt=prompt,
            negative_prompt=negative,
            num_frames=49,
            height=480,
            width=720,
            num_inference_steps=30,
            guidance_scale=5.0,
        ).frames[0]

        elapsed = time.time() - clip_start
        output_path = f"{OUTPUT_DIR}/{shot_id}.mp4"
        export_to_video(video, output_path, fps=8)

        size_mb = os.path.getsize(output_path) / (1024 * 1024)
        print(f"   ✅ Done ({elapsed:.0f}s, {size_mb:.1f} MB)")
        success += 1

    except Exception as e:
        elapsed = time.time() - clip_start
        print(f"   ❌ Failed ({elapsed:.0f}s): {str(e)[:80]}")
        failed += 1
        failed_ids.append(shot_id)

    # Small break between clips
    time.sleep(2)

# %% [markdown]
# ## Cell 5: Final Summary

# %%
total_time = time.time() - batch_start

print("\n" + "=" * 70)
print("🎉 BATCH GENERATION COMPLETE!")
print("=" * 70)
print(f"\n✅ Success: {success}/{len(AI_PROMPTS)}")
print(f"❌ Failed:  {failed}/{len(AI_PROMPTS)}")
print(f"⏱️  Total time: {total_time/60:.1f} minutes")
print(f"📁 Output folder: {OUTPUT_DIR}")

if failed_ids:
    print(f"\n⚠️  Failed shot IDs:")
    for fid in failed_ids:
        print(f"   - {fid}")

# List all files
print(f"\n📦 Generated files:")
for f in sorted(os.listdir(OUTPUT_DIR)):
    size = os.path.getsize(f"{OUTPUT_DIR}/{f}") / (1024 * 1024)
    print(f"   ✓ {f} ({size:.1f} MB)")

# Create zip for easier download
import shutil
print(f"\n📦 Creating zip archive...")
shutil.make_archive("/kaggle/working/ai_clips", "zip", OUTPUT_DIR)
zip_size = os.path.getsize("/kaggle/working/ai_clips.zip") / (1024 * 1024)
print(f"✅ Zip created: ai_clips.zip ({zip_size:.1f} MB)")