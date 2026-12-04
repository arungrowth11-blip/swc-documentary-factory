"""
SWC Factory v12 - Master Orchestrator
One command: python run.py config.yaml
Runs 9 stages with auto-recovery + logging.
"""
import os
import sys
import json
import subprocess
import time
import yaml
from pathlib import Path
from datetime import datetime

FACTORY_DIR = Path(__file__).parent
SCRIPTS_DIR = Path("C:/SWC/scripts")
WORKING_DIR = Path("C:/SWC/working")
LOG_DIR = FACTORY_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

sys.path.insert(0, str(FACTORY_DIR))
from validate import validate_script, validate_package, validate_assembly, validate_config


def log(msg, level="INFO"):
    ts = datetime.now().strftime("%H:%M:%S")
    icons = {"INFO": ".", "OK": "OK", "WARN": "!!", "FAIL": "XX", "RUN": ">>"}
    icon = icons.get(level, ".")
    line = f"[{ts}] [{icon}] {msg}"
    print(line)
    logfile = LOG_DIR / f"run_{datetime.now().strftime('%Y-%m-%d')}.log"
    with open(logfile, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def find_current_folder(topic_slug):
    candidates = list(WORKING_DIR.glob(f"*{topic_slug}*/documentary_package.json"))
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0].parent


def run_script(script_name, topic_slug, topic=None, timeout=1800):
    """Run a script with proper UTF-8 handling. Binary mode + manual decode."""
    script_path = SCRIPTS_DIR / script_name
    if not script_path.exists():
        return False, f"Script not found: {script_path}"

    env = os.environ.copy()
    env["SWC_TOPIC_SLUG"] = topic_slug
    if topic:
        env["SWC_TOPIC"] = topic
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    log(f"Running: {script_name}", "RUN")
    try:
        # Use Popen with binary mode - no text=True, no encoding=
        # We decode manually with errors="replace" to never crash
        proc = subprocess.Popen(
            [sys.executable, str(script_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(SCRIPTS_DIR)
        )
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return False, "TIMEOUT"

        # Decode manually - never raise, replace bad bytes
        stdout = stdout_bytes.decode("utf-8", errors="replace") if stdout_bytes else ""
        stderr = stderr_bytes.decode("utf-8", errors="replace") if stderr_bytes else ""
        output = stdout + "\n" + stderr

        return proc.returncode == 0, output
    except Exception as e:
        return False, f"Exception: {type(e).__name__}: {str(e)[:200]}"

def stage_01_script(config, topic_slug):
    # SKIP if valid package exists (preserve expanded shotlist)
    _existing = find_current_folder(topic_slug)
    if _existing:
        _pkg_file = _existing / "documentary_package.json"
        if _pkg_file.exists():
            try:
                with open(_pkg_file, "r", encoding="utf-8") as _f:
                    _p = json.load(_f)
                _shots = len(_p.get("shotlist", []))
                _wc = len(_p.get("script", {}).get("full_text", "").split())
                if _shots >= 60 and _wc >= 1400:
                    log(f"SKIP Stage 1: {_shots} shots, {_wc} words -- using existing", "OK")
                    log(f"Folder: {_existing.name}", "OK")
                    return True, _existing
                else:
                    log(f"Package incomplete ({_shots} shots, {_wc} words) -- regenerating", "WARN")
            except Exception as _e:
                log(f"Package read error: {_e}", "WARN")

    log("STAGE 1: Script Generation", "RUN")

    for attempt in range(1, config["validation"]["max_script_retries"] + 1):
        ok, out = run_script("01_generate_script.py", topic_slug, topic=config["video"]["topic"], timeout=900)
        if not ok:
            log(f"Attempt {attempt}: Script failed: {(out or '')[-200:]}", "FAIL")
            time.sleep(5)
            continue

        folder = find_current_folder(topic_slug)
        if not folder:
            log(f"Folder not found for slug: {topic_slug}", "FAIL")
            return False, None

        pkg_file = folder / "documentary_package.json"
        with open(pkg_file, "r", encoding="utf-8") as f:
            package = json.load(f)

        script = package.get("script", {}).get("full_text", "")
        hook = package.get("hook", "")

        # Header leak auto-recovery
        if "**" in script or "Act One" in script or "Act Two" in script:
            log("Header leak detected  running fix_script_headers_v2.py", "WARN")
            run_script("fix_script_headers_v2.py", topic_slug, topic=config["video"]["topic"], timeout=120)
            with open(pkg_file, "r", encoding="utf-8") as f:
                package = json.load(f)
            script = package.get("script", {}).get("full_text", "")

        # Title corruption auto-recovery
        titles = package.get("titles", [])
        bad_titles = any(not isinstance(t, str) or "shotlist" in str(t).lower() for t in titles)
        if bad_titles:
            log("Title corruption  running fix_titles.py", "WARN")
            run_script("fix_titles.py", topic_slug, topic=config["video"]["topic"], timeout=120)
            with open(pkg_file, "r", encoding="utf-8") as f:
                package = json.load(f)

        # Shotlist <60 auto-recovery
        if len(package.get("shotlist", [])) < 60:
            log(f"Shotlist too small ({len(package.get('shotlist', []))})  fix_package_v11.py", "WARN")
            run_script("fix_package_v11.py", topic_slug, topic=config["video"]["topic"], timeout=600)
            with open(pkg_file, "r", encoding="utf-8") as f:
                package = json.load(f)

        # Validate
        valid, errors = validate_script(script, hook, config)
        if not valid:
            log(f"Attempt {attempt}: Validation failed:", "FAIL")
            for e in errors:
                log(f"  * {e}", "FAIL")
            if attempt < config["validation"]["max_script_retries"]:
                time.sleep(10)
            continue

        log(f"Script valid: {len(script.split())} words, {len(package.get('shotlist', []))} shots", "OK")
        log(f"Folder: {folder.name}", "OK")
        return True, folder

    return False, None


def stage_02_graphics(config, topic_slug):
    log("STAGE 2: Graphics Pipeline", "RUN")
    ok, _ = run_script("01e_convert_ai_to_graphics.py", topic_slug, topic=config["video"]["topic"], timeout=600)
    if not ok:
        log("AIgraphics failed (continuing)", "WARN")
    ok, _ = run_script("08b_generate_graphics_universal.py", topic_slug, topic=config["video"]["topic"], timeout=900)
    if not ok:
        log("Graphics render failed (continuing)", "WARN")
    else:
        log("Graphics ready", "OK")
    return True


def stage_03_voice(config, topic_slug):
    log("STAGE 3: Voice Generation", "RUN")
    ok, out = run_script("02b_generate_english_voice.py", topic_slug, topic=config["video"]["topic"], timeout=600)
    if not ok:
        log(f"Voice failed: {(out or '')[-200:]}", "FAIL")
        return False
    log("Voice ready", "OK")
    return True


def stage_04_clips(config, topic_slug):
    log("STAGE 4: Clip Downloads (~20-30 min)", "RUN")
    ok, _ = run_script("05b_multi_source_downloader.py", topic_slug, topic=config["video"]["topic"], timeout=3600)
    if not ok:
        log("Main downloader had issues (continuing)", "WARN")

    # Force-fix missing
    run_script("05e_fix_missing_14.py", topic_slug, topic=config["video"]["topic"], timeout=1200)

    # Build mapping
    ok, out = run_script("06_build_mapping.py", topic_slug, topic=config["video"]["topic"], timeout=300)
    if not ok:
        log(f"Mapping failed: {(out or '')[-200:]}", "FAIL")
        return False

    # Parse match count
    import re
    m = re.search(r"Matched:\s*(\d+)/(\d+)", out)
    if m:
        matched, total = int(m.group(1)), int(m.group(2))
        pct = matched / total * 100
        if pct >= 90:
            log(f"Mapping: {matched}/{total} ({pct:.1f}%)", "OK")
        else:
            log(f"Mapping too low: {matched}/{total} ({pct:.1f}%)", "FAIL")
            return False
    else:
        log("Could not parse mapping result", "WARN")

    return True


def stage_05_subtitles(config, topic_slug):
    log("STAGE 5: Subtitles", "RUN")
    ok1, _ = run_script("20b_srt_english.py", topic_slug, topic=config["video"]["topic"], timeout=300)
    if ok1:
        log("English SRT ready", "OK")
    else:
        log("English SRT failed", "WARN")

    ok2, _ = run_script("21b_srt_hindi.py", topic_slug, topic=config["video"]["topic"], timeout=900)
    if ok2:
        log("Hindi SRT ready", "OK")
    else:
        log("Hindi SRT failed", "WARN")

    return ok1 and ok2


def stage_06_assembly(config, topic_slug):
    log("STAGE 6: Video Assembly (~40 min)", "RUN")

    ok, out = run_script("07c_assemble_buyborrowdie.py", topic_slug, topic=config["video"]["topic"], timeout=3600)
    if not ok:
        log(f"07c failed: {(out or '')[-200:]}", "FAIL")
        return False
    log("video_with_voice.mp4 ready", "OK")

    ok, out = run_script("10b_final_assembly_v5.py", topic_slug, topic=config["video"]["topic"], timeout=3600)
    if not ok:
        log(f"10b failed: {(out or '')[-200:]}", "FAIL")
        return False

    folder = find_current_folder(topic_slug)
    final = folder / "SWC_FINAL_video.mp4"
    valid, errors = validate_assembly(final, config)
    if not valid:
        for e in errors:
            log(f"  * {e}", "FAIL")
        return False
    log("SWC_FINAL_video.mp4 ready", "OK")
    return True


def stage_07_review(config, topic_slug):
    log("STAGE 7: Director Review", "RUN")
    ok, _ = run_script("14_director_review.py", topic_slug, topic=config["video"]["topic"], timeout=1200)

    folder = find_current_folder(topic_slug)
    report_file = folder / "director_review_full.json"
    if report_file.exists():
        with open(report_file, "r", encoding="utf-8") as f:
            report = json.load(f)
        scores = report.get("scores", {})
        overall = scores.get("overall", 0)
        grade = scores.get("grade", "?")
        log(f"Overall: {overall}/100 ({grade})", "OK" if overall >= 82 else "WARN")

        comp = report.get("compliance_summary", {})
        log(f"Compliance: {comp.get('pass', 0)} PASS, "
            f"{comp.get('warn', 0)} WARN, {comp.get('fail', 0)} FAIL",
            "OK" if comp.get("fail", 0) == 0 else "WARN")
    return True


def stage_08_thumbnail(config, topic_slug):
    log("STAGE 8: Thumbnail", "RUN")
    ok, _ = run_script("16c_quick_thumbnail.py", topic_slug, topic=config["video"]["topic"], timeout=300)
    if ok:
        log("Thumbnail ready", "OK")
    else:
        log("Thumbnail failed", "WARN")
    return ok


def stage_09_shorts(config, topic_slug):
    log("STAGE 9: Shorts Generation", "RUN")
    ok, _ = run_script("22_make_shorts.py", topic_slug, topic=config["video"]["topic"], timeout=1200)
    if ok:
        log("3 Shorts ready", "OK")
    else:
        log("Shorts failed", "WARN")
    return ok


# 
# MAIN
# 
def main(config_path):
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    validate_config(config, config_path)

    topic_slug = config["video"]["topic_slug"]
    topic = config["video"]["topic"]

    log("=" * 60)
    log(f"SWC FACTORY v12 - START", "OK")
    log(f"Topic: {topic}", "OK")
    log(f"Slug: {topic_slug}", "OK")
    log(f"Target: {config['video']['target_minutes']} min", "OK")
    log("=" * 60)

    start = time.time()
    stages = [
        ("01_script", stage_01_script),
        ("02_graphics", stage_02_graphics),
        ("03_voice", stage_03_voice),
        ("04_clips", stage_04_clips),
        ("05_subtitles", stage_05_subtitles),
        ("06_assembly", stage_06_assembly),
        ("07_review", stage_07_review),
        ("08_thumbnail", stage_08_thumbnail),
        ("09_shorts", stage_09_shorts),
    ]

    results = {}
    for name, func in stages:
        try:
            result = func(config, topic_slug)
            results[name] = result[0] if isinstance(result, tuple) else result
        except Exception as e:
            log(f"Stage {name} crashed: {e}", "FAIL")
            results[name] = False

        if not results[name] and config["validation"].get("fail_fast", False):
            log("Fail-fast enabled - stopping", "FAIL")
            break

    elapsed = time.time() - start
    log("=" * 60)
    log(f"FACTORY COMPLETE - {elapsed/60:.1f} min",
        "OK" if all(results.values()) else "WARN")
    for name, ok in results.items():
        log(f"  {'OK' if ok else 'XX'}  {name}", "OK" if ok else "FAIL")
    log("=" * 60)

    folder = find_current_folder(topic_slug)
    if folder:
        log("OUTPUT FILES:", "OK")
        log(f"  Video:     {folder / 'SWC_FINAL_video.mp4'}")
        log(f"  Thumbnail: {folder / 'thumbnails'}")
        log(f"  Shorts:    {folder / 'shorts'}")
        log(f"  Review:    {folder / 'director_review_full.json'}")
        log("")
        log("NEXT STEPS (manual):", "WARN")
        log("  1. YouTube Studio  Upload SWC_FINAL_video.mp4")
        log("  2. Upload thumbnail + EN/HI subtitles")
        log("  3. Made for Kids = OFF, Auto-dub = OFF, Category = People & Blogs")
        log("  4. Publish  Public")
        log("  5. After 24h  pin comment")
        log("  6. Upload 3 Shorts over 3 days (6 PM IST)")


if __name__ == "__main__":
    config_path = sys.argv[1] if len(sys.argv) > 1 else str(FACTORY_DIR / "config.yaml")
    if not Path(config_path).exists():
        print(f"Config not found: {config_path}")
        sys.exit(1)
    main(config_path)
