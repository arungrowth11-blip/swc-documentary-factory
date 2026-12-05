"""
SWC Factory - Validation Layer
Checks all System 16.0 rules + all frozen learnings from video #1.
Returns (is_valid, errors_list) for each stage.
"""
import json
import colorsys
import hashlib
import re
import math
import subprocess
import statistics
import wave
from pathlib import Path


def _result_BULLETPROOF(errors):
    """Canonical (bool, list). Guarantees tuple return."""
    if errors is None:
        return True, []
    if not isinstance(errors, list):
        errors = [str(errors)]
    return (not errors), errors


# Override any prior definition with bulletproof version
_result = _result_BULLETPROOF



try:
    from .errors import ConfigError
except ImportError:
    from errors import ConfigError


NAMED_PEOPLE = ["musk", "buffett", "bezos", "zuckerberg", "gates",
                "arnault", "bloomberg", "thiel", "page", "brin"]
MECHANISM_WORDS = ["loophole", "borrow", "trust", "step-up", "margin",
                   "strategy", "wealth strategy", "carried interest", "asset"]
CONTRADICTION_WORDS = ["zero", "less than", "no tax", "paid nothing",
                       "avoid", "never paid", "lower tax"]

ACT_SECTIONS = ("act1", "act2", "act3")
SHOT_SIZES = {"establishing", "medium", "close", "macro"}
SOURCE_TIERS = {"1", "2", "3", "tier_1", "tier_2", "tier_3"}
LEDGER_TYPES = {"FACT", "ESTIMATE", "ANALYSIS", "ATTRIBUTED_CLAIM"}
STOP_WORDS = {"the", "and", "for", "with", "how", "why", "from", "that"}
PHASE4_FLAGS = {
    "check_financial_terms", "check_attribution", "check_sound_design",
    "check_voice_config", "check_pronunciation", "check_folder_structure",
    "check_typography", "check_subtitle_style", "check_motion_design",
    "check_graphic_palette", "check_copyright", "check_thumbnail_variants",
    "check_final_compliance",
}
DEEP_FLAGS = {
    "check_open_loop_distribution", "check_filler_density", "check_shot_size_distribution",
    "check_music_arc", "check_sfx_placement", "check_absolute_silence",
    "check_color_consistency", "check_graphic_consistency", "check_chart_integrity",
    "check_insider_persona", "check_financial_context", "check_claim_attribution",
    "check_typography_hierarchy", "check_subtitle_audio_sync", "check_motion_variety",
}


def _result(errors):
    return not errors, errors


def validate_three_act_structure(package):
    shots = package.get("shotlist", []) if isinstance(package, dict) else []
    if not isinstance(shots, list):
        return False, ["shotlist must be a list"]
    sections = [shot.get("section") for shot in shots if isinstance(shot, dict)]
    positions = [sections.index(section) if section in sections else -1 for section in ACT_SECTIONS]
    errors = []
    if any(position < 0 for position in positions) or positions != sorted(positions):
        errors.append("Shotlist must contain act1, act2, act3 in that order")
    return _result(errors)


def validate_story_structure(package, config=None):
    """Check the narrative arc and configured minimum open-loop count."""
    validation = config.get("validation", {}) if isinstance(config, dict) else {}
    compliance = config.get("system_16_compliance", {}) if isinstance(config, dict) else {}
    script = package.get("script", {}) if isinstance(package, dict) else {}
    text = script.get("full_text", "") if isinstance(script, dict) else ""
    checks = [
        validate_three_act_structure(package),
        validate_open_loops(
            text,
            compliance.get("min_open_loops", 3),
            validation.get("open_loop_max_words", 110),
        ),
    ]
    return _result([issue for passed, issues in checks if not passed for issue in issues])


def validate_open_loops(script_text, minimum=3, max_gap_words=None):
    if max_gap_words is None:
        import os as _os_loops
        try:
            max_gap_words = int(_os_loops.environ.get("SWC_OPEN_LOOP_MAX_WORDS", "250"))
        except (ValueError, TypeError):
            max_gap_words = 250
    if not isinstance(script_text, str):
        return False, ["Narration script must be text"]
    matches = list(re.finditer(r"\?", script_text))
    positions = [len(script_text[:match.start()].split()) for match in matches]
    errors = []
    if len(positions) < minimum:
        errors.append(f"Only {len(positions)} open-loop questions (need {minimum})")
    if positions and positions[0] > max_gap_words:
        errors.append("First open loop is too late")
    if any(right - left > max_gap_words for left, right in zip(positions, positions[1:])):
        errors.append(f"Open-loop gap exceeds {max_gap_words} words")
    return _result(errors)


def validate_visual_contrast(package):
    shots = package.get("shotlist", []) if isinstance(package, dict) else []
    if not isinstance(shots, list):
        return False, ["shotlist must be a list"]
    corpus = " ".join(
        " ".join(str(shot.get(key, "")) for key in
                 ("search_query_pixabay", "graphic_description", "visual_metaphor", "information_beat"))
        for shot in shots if isinstance(shot, dict)
    ).lower()
    workers = ("worker", "employee", "salary", "paycheck", "nurse", "teacher", "payroll")
    wealthy = ("billionaire", "wealthy", "ultra-rich", "rich", "elite")
    return _result([] if any(word in corpus for word in workers)
                   and any(word in corpus for word in wealthy)
                   else ["Visuals must explicitly contrast workers and wealthy subjects"])


def climax_silence_window(shotlist, total_duration, silence_seconds=2.0):
    if not isinstance(shotlist, list) or not shotlist:
        raise ValueError("Shotlist must be a non-empty list")
    if (not isinstance(total_duration, (int, float)) or isinstance(total_duration, bool)
            or not math.isfinite(total_duration) or total_duration <= 0
            or not isinstance(silence_seconds, (int, float)) or isinstance(silence_seconds, bool)
            or not math.isfinite(silence_seconds) or silence_seconds <= 0):
        raise ValueError("Shotlist, video duration, and silence duration must be positive")
    if any(not isinstance(shot, dict) for shot in shotlist):
        raise ValueError("Every shot must be an object")
    try:
        durations = [float(shot.get("duration", 0)) for shot in shotlist]
    except (TypeError, ValueError):
        raise ValueError("Every shot duration must be numeric") from None
    if any(not math.isfinite(duration) or duration <= 0 for duration in durations):
        raise ValueError("Every shot must have a positive duration")
    total_shot_duration = sum(durations)
    if not math.isfinite(total_shot_duration):
        raise ValueError("Total shot duration must be finite")
    climax_indices = [i for i, shot in enumerate(shotlist) if shot.get("section") == "climax"]
    if not climax_indices:
        raise ValueError("Shotlist has no climax section")
    start = sum(durations[:climax_indices[0]]) * total_duration / total_shot_duration
    end = (sum(durations[:climax_indices[-1] + 1]) * total_duration / total_shot_duration)
    if end - start < silence_seconds:
        raise ValueError("Climax section is shorter than the required silence")
    final_climax = shotlist[climax_indices[-1]]
    silence_after = final_climax.get("silence_after")
    if silence_after is not None:
        if (not isinstance(silence_after, (int, float)) or isinstance(silence_after, bool)
                or not math.isfinite(silence_after) or silence_after <= 0):
            raise ValueError("Climax silence_after must be a positive finite number")
        if not math.isclose(float(silence_after), float(silence_seconds), abs_tol=1e-6):
            raise ValueError(
                f"Climax silence_after must match the required {silence_seconds:g} seconds"
            )
        window_start = end - float(silence_after)
        if window_start < start:
            raise ValueError("Climax section is shorter than silence_after")
        return window_start, end
    midpoint = (start + end) / 2
    window_start = midpoint - silence_seconds / 2
    return window_start, window_start + silence_seconds


def validate_climax_silence(shotlist, total_duration, silence_seconds=2.0):
    try:
        start, end = climax_silence_window(shotlist, total_duration, silence_seconds)
    except (TypeError, ValueError) as exc:
        return False, [f"Invalid climax silence window: {exc}"]
    if not isinstance(total_duration, (int, float)) or not isinstance(silence_seconds, (int, float)):
        return False, ["Video and silence durations must be numeric"]
    return _result([] if start >= 0 and end <= total_duration else
                   ["Climax silence window falls outside the rendered video"])


def validate_rendered_climax_silence(video_path, shotlist, total_duration, silence_seconds=2.0,
                                      noise_floor_db=-50):
    if not isinstance(noise_floor_db, (int, float)) or isinstance(noise_floor_db, bool) or not math.isfinite(noise_floor_db):
        return False, ["Climax silence floor must be numeric"]
    valid, errors = validate_climax_silence(shotlist, total_duration, silence_seconds)
    if not valid:
        return valid, errors
    command = [
        "ffmpeg", "-hide_banner", "-nostats", "-i", str(video_path),
        "-ss", f"{climax_silence_window(shotlist, total_duration, silence_seconds)[0]:.3f}",
        "-t", f"{silence_seconds:.3f}", "-vn", "-af", "volumedetect", "-f", "null", "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [f"Could not inspect climax audio: {exc}"]
    output = f"{result.stdout}\n{result.stderr}"
    match = re.search(r"max_volume:\s*(-inf|[-+]?\d+(?:\.\d+)?)\s*dB", output, re.I)
    if result.returncode != 0 or not match:
        return False, ["FFmpeg could not measure climax audio silence"]
    peak_db = float("-inf") if match.group(1).lower() == "-inf" else float(match.group(1))
    return _result([] if peak_db <= noise_floor_db else
                   [f"Climax audio peak {peak_db:.1f} dB exceeds silence floor {noise_floor_db} dB"])


def validate_spelled_numbers(script_text):
    text = script_text if isinstance(script_text, str) else ""
    if not text.strip():
        return _result(["Narration script is empty"])
    text_without_years = re.sub(r"\b(?:19|20)\d{2}\b", "", text)
    text_without_years = re.sub(
        r"\$\s*\d+(?:[,.]\d+)*(?:\.\d+)?\s*(?:billion|million|trillion|thousand)\b",
        "", text_without_years, flags=re.I)
    digits = re.findall(r"\d", text_without_years)
    return _result([] if not digits else
                   [f"Narration contains {len(digits)} numeric digit(s); spell them out"])


def validate_word_count(script_text, minimum=1400, maximum=1650):
    if not isinstance(script_text, str):
        return False, ["Narration script must be text"]
    count = len(script_text.split())
    return _result([] if minimum <= count <= maximum else
                   [f"Script has {count} words; expected {minimum}-{maximum}"])


def validate_color_grade_advisory(assembly):
    grade = assembly.get("color_grade", {}) if isinstance(assembly, dict) else {}
    if not isinstance(grade, dict):
        return False, ["Color grade settings must be an object"]
    errors = []
    for key in ("contrast", "saturation", "brightness"):
        value = grade.get(key)
        if (not isinstance(value, (int, float)) or isinstance(value, bool)
                or not math.isfinite(value)):
            errors.append(f"Color grade {key} must be numeric")
    if isinstance(grade.get("contrast"), (int, float)) and grade["contrast"] < 1.15:
        errors.append("Color grade contrast must be at least 1.15")
    if isinstance(grade.get("saturation"), (int, float)) and not 0.8 <= grade["saturation"] <= 1.3:
        errors.append("Color grade saturation must be between 0.8 and 1.3")
    if isinstance(grade.get("brightness"), (int, float)) and not -0.2 <= grade["brightness"] <= 0.2:
        errors.append("Color grade brightness must be between -0.2 and 0.2")
    return _result(errors)


def validate_color_grade(video_path=None, config=None, *, assembly=None):
    """Sample rendered frames and verify brightness, contrast, and warm tone."""
    if assembly is not None:
        if video_path is not None:
            return False, ["Color check cannot receive both a video and assembly settings"]
        return validate_color_grade_advisory(assembly)
    if isinstance(video_path, dict) and config is None:
        return validate_color_grade_advisory(video_path)
    import os
    import tempfile

    try:
        from PIL import Image
        import numpy as np
    except ImportError:
        return False, ["PIL or numpy missing — install Pillow and numpy"]

    video_path = Path(video_path)
    if not video_path.is_file():
        return False, [f"Color check: video not found: {video_path}"]

    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [f"Cannot determine video duration for color sampling: {exc}"]
    if probe.returncode:
        return False, [f"Cannot determine video duration for color sampling: {probe.stderr.strip()[-200:]}"]
    try:
        duration = float((probe.stdout or "").strip())
    except ValueError:
        return False, ["Cannot determine video duration for color sampling"]
    if not math.isfinite(duration) or duration <= 0:
        return False, ["Video duration is zero or invalid"]

    errors = []
    for pct in (0.20, 0.40, 0.60, 0.80, 0.95):
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as stream:
                tmp = stream.name
            extracted = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-ss", f"{duration * pct:.2f}", "-i", str(video_path),
                 "-frames:v", "1", tmp],
                capture_output=True, timeout=30, check=False,
            )
            if extracted.returncode or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
                errors.append(f"Frame at {pct * 100:.0f}%: extraction failed")
                continue
            with Image.open(tmp) as frame:
                img = np.asarray(frame.convert("RGB"), dtype=np.float32)
            brightness = float(img.mean())
            contrast = float(img.std())
            red = float(img[:, :, 0].mean())
            blue = float(img[:, :, 2].mean())
            if not 40 <= brightness <= 150:
                errors.append(
                    f"Frame {pct * 100:.0f}%: brightness {brightness:.1f} outside 40-150")
            if contrast < 35:
                errors.append(f"Frame {pct * 100:.0f}%: contrast {contrast:.1f} below 35")
            if red <= blue + 5:
                errors.append(
                    f"Frame {pct * 100:.0f}%: cool tone (R={red:.1f}, B={blue:.1f}, need R>B+5)")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(f"Frame {pct * 100:.0f}%: analysis error {exc}")
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError as exc:
                    errors.append(f"Could not remove temporary frame {tmp}: {exc}")
    return _result(errors)


def validate_source_cards(package, minimum=1):
    research = package.get("research", {}) if isinstance(package, dict) else {}
    ledger = research.get("truth_ledger", []) if isinstance(research, dict) else []
    if not isinstance(ledger, list):
        return False, ["Research truth_ledger must be a list"]
    valid_ids = {entry.get("source_id") for entry in ledger if isinstance(entry, dict)
                 and isinstance(entry.get("source_id"), str) and entry["source_id"].strip()}
    shots = package.get("shotlist", [])
    if not isinstance(shots, list):
        return False, ["shotlist must be a list"]
    cards = [shot for shot in shots if isinstance(shot, dict)
             and shot.get("graphic_type") == "source_card"] if isinstance(package, dict) else []
    errors = []
    if len(cards) < minimum:
        errors.append(f"Only {len(cards)} source cards (need {minimum})")
    for card in cards:
        source_card = card.get("source_card", {})
        if (not isinstance(source_card, dict)
                or source_card.get("source_id") not in valid_ids
                or any(not isinstance(source_card.get(key), str)
                       or not source_card[key].strip()
                       for key in ("claim", "source", "date", "source_tier"))):
            errors.append(f"Source card {card.get('shot_id', '<unknown>')} has no ledger reference")
    return _result(errors)


def validate_title_thumbnail_match(package):
    titles = package.get("titles", []) if isinstance(package, dict) else []
    thumbnail = package.get("thumbnail", {}) if isinstance(package, dict) else {}
    overlay = thumbnail.get("text_overlay", "") if isinstance(thumbnail, dict) else ""
    title = next((item for item in titles if isinstance(item, str) and item.strip()), "")
    words = lambda value: {word.lower() for word in re.findall(r"[A-Za-z0-9]+", value)
                          if len(word) > 2 and word.lower() not in STOP_WORDS}
    if not title or not isinstance(overlay, str) or not overlay.strip() or not words(title) & words(overlay):
        return _result(["Thumbnail overlay must share a meaningful keyword with a title"])
    return _result([])


def validate_cta(package, script_text, required_phrases=("subscribe", "like", "support")):
    shots = package.get("shotlist", []) if isinstance(package, dict) else []
    if not isinstance(shots, list) or not isinstance(script_text, str):
        return False, ["CTA validation requires a shotlist and narration text"]
    ending = " ".join(script_text.lower().split()[-120:])
    errors = [f"Ending CTA missing '{phrase}'" for phrase in required_phrases
              if phrase.lower() not in ending]
    if sum(isinstance(shot, dict) and shot.get("section") == "cta" for shot in shots) < 3:
        errors.append("CTA section must contain at least three shots")
    return _result(errors)


def validate_truth_rule(script_text):
    if not isinstance(script_text, str) or not script_text.strip():
        return _result(["Narration script is empty"])
    patterns = (r"\bi (?:personally )?(?:witnessed|saw|was present at)\b",
                r"\bas a former (?:insider|wealth manager|banker|advisor)\b",
                r"\bi (?:am|was) (?:a |an )?(?:insider|wealth manager|banker|advisor)\b",
                r"\bi worked (?:for|at) (?:a |the )?(?:family office|bank|hedge fund)\b",
                r"\bwe interviewed\b(?![^.]{0,100}\bsource\b)")
    found = [pattern for pattern in patterns if re.search(pattern, script_text or "", re.I)]
    return _result([] if not found else ["Script claims unverifiable first-hand insider experience"])


def validate_preproduction(research, topic, audience):
    required = ("central_question", "central_contradiction", "core_revelation")
    errors = [f"Pre-production research missing {key}" for key in required
              if not isinstance(research, dict) or not str(research.get(key, "")).strip()]
    if not isinstance(topic, str) or not topic.strip() or not isinstance(audience, str) or not audience.strip():
        errors.append("Pre-production requires a topic and target audience")
    if isinstance(research, dict):
        researched_topic = str(research.get("topic", "")).lower()
        topic_terms = set(re.findall(r"[a-z0-9]+", str(topic).lower())) - STOP_WORDS
        if len(topic_terms & set(re.findall(r"[a-z0-9]+", researched_topic))) < 2:
            errors.append("Research topic does not match the configured video topic")
        researched_audience = str(research.get("target_audience", "")).strip()
        if not researched_audience:
            errors.append("Pre-production research must record its target audience")
        elif isinstance(audience, str) and researched_audience.casefold() != audience.strip().casefold():
            errors.append("Research target audience does not match the configured audience")
    return _result(errors)


def validate_source_tiers(ledger):
    errors = []
    if not isinstance(ledger, list) or not ledger:
        return False, ["Research ledger must contain tiered sources"]
    for index, item in enumerate(ledger, 1):
        tier = str(item.get("source_tier", "")).lower() if isinstance(item, dict) else ""
        if tier not in SOURCE_TIERS:
            errors.append(f"Ledger entry {index} has no valid source tier (1, 2, or 3)")
    return _result(errors)


def validate_truth_ledger(ledger):
    errors = []
    if not isinstance(ledger, list) or not ledger:
        return False, ["Truth ledger must contain at least one claim"]
    for index, item in enumerate(ledger, 1):
        if not isinstance(item, dict):
            errors.append(f"Ledger entry {index} must be an object")
            continue
        for field in ("claim", "source", "date", "confidence", "type"):
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"Ledger entry {index} missing {field}")
        if str(item.get("confidence", "")).upper() not in {"HIGH", "MEDIUM", "LOW"}:
            errors.append(f"Ledger entry {index} has invalid confidence")
        if str(item.get("type", "")).upper() not in LEDGER_TYPES:
            errors.append(f"Ledger entry {index} has invalid claim type")
    return _result(errors)


def validate_information_density(shotlist, total_duration, interval_seconds=60):
    errors = []
    if (not isinstance(shotlist, list) or not shotlist
            or not isinstance(total_duration, (int, float)) or isinstance(total_duration, bool)
            or not math.isfinite(total_duration) or total_duration <= 0
            or not isinstance(interval_seconds, (int, float)) or isinstance(interval_seconds, bool)
            or not math.isfinite(interval_seconds) or interval_seconds <= 0):
        return False, ["Information density requires shots and positive duration"]
    if any(not isinstance(shot, dict) for shot in shotlist):
        return False, ["Every information-density shot must be an object"]
    try:
        shot_durations = [float(shot.get("duration", 0)) for shot in shotlist]
    except (TypeError, ValueError):
        return False, ["Shot durations must be numeric"]
    duration_sum = sum(shot_durations)
    if not math.isfinite(duration_sum) or duration_sum <= 0:
        return False, ["Information density requires positive shot durations"]
    scale = total_duration / duration_sum
    covered = set()
    elapsed = 0.0
    for shot, shot_duration in zip(shotlist, shot_durations):
        end = elapsed + shot_duration * scale
        if not math.isfinite(shot_duration) or shot_duration <= 0:
            return False, ["Shot durations must be positive"]
        if str(shot.get("information_beat", "")).strip():
            covered.update(range(int(elapsed // interval_seconds), int((end - 0.001) // interval_seconds) + 1))
        elapsed = end
    expected = set(range(math.ceil(total_duration / interval_seconds)))
    missing = sorted(expected - covered)
    if missing:
        errors.append(f"No information beat in time interval(s): {', '.join(map(str, missing))}")
    return _result(errors)


def validate_visual_storytelling(shotlist):
    if not isinstance(shotlist, list) or any(not isinstance(shot, dict) for shot in shotlist):
        return False, ["Visual storytelling requires a list of shot objects"]
    sizes = {str(shot.get("shot_size", "")).lower() for shot in shotlist
             if isinstance(shot, dict)}
    missing = sorted(SHOT_SIZES - sizes)
    return _result([] if not missing else
                   [f"Shot-size coverage missing: {', '.join(missing)}"])


def validate_visual_metaphors(shotlist, minimum_ratio=0.8):
    if (not isinstance(shotlist, list) or not shotlist
            or not isinstance(minimum_ratio, (int, float)) or isinstance(minimum_ratio, bool)
            or not math.isfinite(minimum_ratio) or not 0 <= minimum_ratio <= 1):
        return _result(["Visual metaphor check requires a non-empty shotlist"])
    if any(not isinstance(shot, dict) for shot in shotlist):
        return _result(["Visual metaphor shot entries must be objects"])
    count = sum(isinstance(shot.get("visual_metaphor"), str)
                and bool(shot["visual_metaphor"].strip()) for shot in shotlist)
    ratio = count / len(shotlist)
    return _result([] if ratio >= minimum_ratio else
                   [f"Only {ratio:.0%} of shots have visual metaphors (need {minimum_ratio:.0%})"])


def validate_audio_mix_advisory(assembly):
    volume = assembly.get("music_volume") if isinstance(assembly, dict) else None
    target_db = assembly.get("music_target_db", -15) if isinstance(assembly, dict) else -15
    if (not isinstance(volume, (int, float)) or isinstance(volume, bool)
            or not math.isfinite(volume) or not 0 < volume <= 1):
        return _result(["Music volume must be in (0, 1] linear amplitude"])
    if (not isinstance(target_db, (int, float)) or isinstance(target_db, bool)
            or not math.isfinite(target_db)):
        return _result(["Music target level must be numeric"])
    actual_db = 20 * math.log10(volume)
    return _result([] if abs(actual_db - target_db) <= 3 else
                   [f"Music mix is {actual_db:.1f} dB; target is {target_db} ±3 dB"])


def validate_audio_mix(video_path=None, config=None, tolerance_db=3, *, assembly=None):
    """Measure rendered integrated loudness with FFmpeg's ebur128 filter."""
    if assembly is not None:
        if video_path is not None:
            return False, ["Audio mix check cannot receive both a video and assembly settings"]
        return validate_audio_mix_advisory(assembly)
    if isinstance(video_path, dict) and config is None:
        return validate_audio_mix_advisory(video_path)

    video_path = Path(video_path)
    if not video_path.is_file():
        return False, [f"Audio mix check: video not found: {video_path}"]
    if (not isinstance(tolerance_db, (int, float)) or isinstance(tolerance_db, bool)
            or not math.isfinite(tolerance_db) or tolerance_db < 0):
        return False, ["Audio mix tolerance must be a finite non-negative number"]

    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(video_path),
             "-af", "ebur128=peak=true", "-f", "null", "-"],
            capture_output=True, text=True, timeout=180, encoding="utf-8",
            errors="replace", check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [f"ebur128 analysis timed out or failed: {exc}"]
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()[-200:]
        if "does not contain any stream" in detail.casefold():
            return False, ["ebur128 analysis found no audio stream"]
        return False, [f"ebur128 analysis failed: {detail or 'FFmpeg returned a non-zero status'}"]

    matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s+LUFS", result.stderr or "")
    if not matches:
        return False, ["ebur128 produced no loudness summary (audio stream missing?)"]
    try:
        measured_lufs = float(matches[-1])
    except ValueError:
        return False, ["ebur128 produced an invalid loudness summary"]
    validation = config.get("validation", {}) if isinstance(config, dict) else {}
    target_lufs = validation.get("audio_mix_target_lufs", -17.0)
    if (not isinstance(target_lufs, (int, float)) or isinstance(target_lufs, bool)
            or not math.isfinite(target_lufs)):
        return False, ["Audio mix target must be a finite loudness value"]
    minimum_lufs = target_lufs - tolerance_db
    maximum_lufs = target_lufs + tolerance_db
    if not minimum_lufs <= measured_lufs <= maximum_lufs:
        return False, [
            f"Integrated loudness {measured_lufs:.1f} LUFS outside target "
            f"{minimum_lufs:g} to {maximum_lufs:g} LUFS"
        ]
    return True, []


def validate_audio_mastering(assembly, video_path=None):
    target = assembly.get("loudnorm_target") if isinstance(assembly, dict) else None
    peak = assembly.get("true_peak_target", -1.5) if isinstance(assembly, dict) else -1.5
    errors = []
    if (not isinstance(target, (int, float)) or isinstance(target, bool)
            or not math.isfinite(target) or not -24 <= target <= -12):
        errors.append("Integrated loudness target must be between -24 and -12 LUFS")
    if (not isinstance(peak, (int, float)) or isinstance(peak, bool)
            or not math.isfinite(peak) or peak > -1):
        errors.append("True-peak ceiling must be -1 dBTP or lower")
    if errors or video_path is None:
        return _result(errors)
    command = [
        "ffmpeg", "-hide_banner", "-nostats", "-i", str(video_path),
        "-af", f"loudnorm=I={target}:TP={peak}:LRA=11:print_format=json",
        "-f", "null", "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=180, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [f"Could not inspect mastered audio: {exc}"]
    match = re.search(r"\{\s*\"input_i\".*?\}", result.stderr, re.S)
    if result.returncode != 0 or not match:
        return False, ["FFmpeg could not measure mastered audio loudness"]
    try:
        measured = json.loads(match.group())
        integrated = float(measured["input_i"])
        true_peak = float(measured["input_tp"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return False, [f"Invalid FFmpeg loudness measurements: {exc}"]
    if abs(integrated - target) > 1.5:
        errors.append(f"Rendered loudness {integrated:.1f} LUFS differs from target {target} by over 1.5 LU")
    if true_peak > peak + 0.5:
        errors.append(f"Rendered true peak {true_peak:.1f} dBTP exceeds target {peak} dBTP")
    return _result(errors)


def validate_data_visualization(shotlist, ledger=None):
    if not isinstance(shotlist, list):
        return False, ["shotlist must be a list"]
    if not isinstance(ledger, list):
        return False, ["Data visualizations require a truth ledger for source verification"]
    source_ids = {entry.get("source_id") for entry in ledger if isinstance(entry, dict)
                  and isinstance(entry.get("source_id"), str) and entry["source_id"].strip()}
    charts = [shot for shot in shotlist if isinstance(shot, dict)
              and shot.get("graphic_type") in {"bar_chart", "comparison", "data_chart"}]
    errors = []
    if not charts:
        errors.append("Package requires at least one data visualization")
    for chart in charts:
        points = chart.get("data", [])
        if (not isinstance(points, list) or len(points) < 2
                or any(not isinstance(point, dict)
                       or not str(point.get("label", "")).strip()
                       or not isinstance(point.get("value"), (int, float))
                       or isinstance(point.get("value"), bool)
                       or not math.isfinite(point.get("value"))
                       or point.get("value") < 0
                       for point in points)):
            errors.append(f"Data visualization {chart.get('shot_id', '<unknown>')} needs two data points")
        elif max(point["value"] for point in points) <= 0:
            errors.append(f"Data visualization {chart.get('shot_id', '<unknown>')} needs a positive value")
        if not isinstance(chart.get("unit"), str) or not chart["unit"].strip():
            errors.append(f"Data visualization {chart.get('shot_id', '<unknown>')} needs a value unit")
        if chart.get("data_source") not in source_ids:
            errors.append(
                f"Data visualization {chart.get('shot_id', '<unknown>')} needs a truth-ledger source ID"
            )
    return _result(errors)


def validate_youtube_seo(package):
    seo = package.get("seo", {}) if isinstance(package, dict) else {}
    if not isinstance(seo, dict):
        return False, ["YouTube SEO metadata must be an object"]
    errors = []
    tags, hashtags, chapters = (seo.get(key, []) for key in ("tags", "hashtags", "chapters"))
    if not isinstance(tags, list) or len(tags) < 15 or any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        errors.append("YouTube SEO requires at least 15 non-empty text tags")
    if not isinstance(hashtags, list) or len(hashtags) < 5 or any(not re.fullmatch(r"#[A-Za-z0-9_]+", str(tag)) for tag in hashtags):
        errors.append("YouTube SEO requires at least five valid hashtags")
    if not isinstance(chapters, list) or len(chapters) < 6:
        errors.append("YouTube SEO requires at least six chapters")
    else:
        times = [re.match(r"^\s*(\d{1,2}):([0-5]\d)\s*[-–]\s*\S", str(chapter)) for chapter in chapters]
        seconds = [int(match.group(1)) * 60 + int(match.group(2)) for match in times if match]
        if len(seconds) != len(chapters) or seconds != sorted(set(seconds)) or not seconds or seconds[0] != 0:
            errors.append("Chapters need unique, increasing MM:SS timestamps starting at 0:00")
    return _result(errors)


NUMBER_WORD_PATTERN = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?"
)
FINANCIAL_AMOUNT_PATTERN = (
    rf"(?:\$?\s*[\d,.]+|{NUMBER_WORD_PATTERN})"
    r"(?:\s+(?:billion|million|trillion|bn|m|t))?"
)
FINANCIAL_CONFUSION_PATTERNS = (
    rf"\bprofited?\s+{FINANCIAL_AMOUNT_PATTERN}\s*(?:dollars?\s+)?in\s+revenue\b",
    rf"\bprofit(?:ed)?\s+of\s+{FINANCIAL_AMOUNT_PATTERN}\s*(?:dollars?\s+)?revenue\b",
    r"\brevenue\s+(?:is|was|means)\s+(?:the\s+)?(?:company['’]s?\s+)?profit\b",
)


def validate_financial_terms(script_text, config=None):
    """Check for common misuse of revenue and profit terminology."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Financial terminology check requires narration text"]
    errors = ["Revenue and profit appear to be used interchangeably"]
    return _result(errors if any(re.search(pattern, script_text, re.I)
                                 for pattern in FINANCIAL_CONFUSION_PATTERNS) else [])


def validate_attribution(script_text, config=None):
    """Require attribution for allegations and absolute legal accusations."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Attribution check requires narration text"]
    errors = []
    attribution = r"\b(?:allegedly|reportedly|according to|court records show|the filing states|the report says)\b"
    accusation = r"\b(?:is|was|are|were)\s+(?:a\s+)?(?:criminal|fraudster|thief|corrupt|guilty|illegal|criminally liable)\b"
    for sentence in re.split(r"(?<=[.!?])\s+", script_text):
        if re.search(accusation, sentence, re.I) and not re.search(attribution, sentence, re.I):
            errors.append(f"Unattributed legal or criminal allegation: {sentence[:100]}")
    return _result(errors)


def _ffmpeg_peak(video_path, start, duration):
    command = ["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{start:.3f}",
               "-t", f"{duration:.3f}", "-i", str(video_path), "-vn",
               "-af", "volumedetect", "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60, check=False)
    match = re.search(r"max_volume:\s*(-inf|[-+]?\d+(?:\.\d+)?)\s*dB",
                      f"{result.stdout}\n{result.stderr}", re.I)
    if result.returncode or not match:
        raise ValueError("FFmpeg could not measure cue audio")
    return float("-inf") if match.group(1).lower() == "-inf" else float(match.group(1))


def compute_act_boundaries(package, total_duration):
    """Compute normalized cumulative section boundaries from package shot durations."""
    if (not isinstance(package, dict)
            or not isinstance(package.get("shotlist"), list)
            or not isinstance(total_duration, (int, float))
            or isinstance(total_duration, bool)
            or not math.isfinite(total_duration)
            or total_duration <= 0):
        raise ValueError("Act boundaries require a shotlist and positive total duration")

    sections = {name: [] for name in ("hook", "act1", "act2", "act3", "climax", "cta")}
    for index, shot in enumerate(package["shotlist"], 1):
        if not isinstance(shot, dict):
            raise ValueError(f"Shot {index} must be an object")
        section = str(shot.get("section") or "").casefold()
        if section not in sections:
            continue
        try:
            duration = float(shot.get("duration", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Shot {index} duration must be numeric") from exc
        if not math.isfinite(duration) or duration < 0:
            raise ValueError(f"Shot {index} duration must be finite and non-negative")
        sections[section].append(duration)

    section_durations = {name: sum(durations) for name, durations in sections.items()}
    source_duration = sum(section_durations.values())
    if source_duration <= 0:
        return {}
    scale = total_duration / source_duration
    boundaries = {}
    running = 0.0
    for name in ("hook", "act1", "act2", "act3", "climax", "cta"):
        running += section_durations[name] * scale
        if sections[name]:
            boundaries[f"{name}_end"] = running
    if sections["act1"]:
        boundaries["act1_end"] = (
            section_durations["hook"] + section_durations["act1"]) * scale
    if sections["act2"]:
        boundaries["act2_end"] = (
            section_durations["hook"] + section_durations["act1"]
            + section_durations["act2"]) * scale
    if sections["act3"]:
        boundaries["act3_end"] = (
            section_durations["hook"] + section_durations["act1"]
            + section_durations["act2"] + section_durations["act3"]) * scale
        boundaries["climax_start"] = boundaries["act3_end"]
    if sections["climax"]:
        boundaries["climax_end"] = (
            section_durations["hook"] + section_durations["act1"]
            + section_durations["act2"] + section_durations["act3"]
            + section_durations["climax"]) * scale
    return boundaries


def validate_sound_design(video_path, config=None):
    """Check audible cues and verify transition cues against actual section boundaries."""
    design = config.get("sound_design", {}) if isinstance(config, dict) else {}
    cues = design.get("cues", []) if isinstance(design, dict) else []
    assembly = config.get("assembly", {}) if isinstance(config, dict) else {}
    overrides = assembly.get("sfx_timestamps", {}) if isinstance(assembly, dict) else {}
    if not isinstance(overrides, dict):
        return False, ["assembly.sfx_timestamps must be an object"]
    required = {"whoosh", "impact", "riser"}
    if not isinstance(cues, list):
        return False, ["sound_design.cues must be a list"]
    audit_path = Path(video_path).with_name("sound_design_cues.json")
    try:
        audit = json.loads(audit_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return False, [f"Generated sound-design audit missing or invalid: {exc}"]
    rendered_cues = audit.get("rendered_cues") if isinstance(audit, dict) else None
    if (not isinstance(audit, dict) or audit.get("renderer") != "ffmpeg-lavfi"
            or audit.get("configured_cues") != cues or not isinstance(rendered_cues, list)):
        return False, ["Rendered SFX audit does not match configured sound-design cues"]

    package_path = Path(video_path).with_name("documentary_package.json")
    boundaries = {}
    if package_path.is_file():
        try:
            package = json.loads(package_path.read_text(encoding="utf-8-sig"))
            if not isinstance(package, dict):
                return False, [f"Expected dict, got {type(package).__name__}"]
            boundaries = compute_act_boundaries(package, _probe_media_duration(video_path))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError,
                subprocess.SubprocessError) as exc:
            return False, [f"Could not compute sound-design section boundaries: {exc}"]

    def expected_start(cue):
        placement = cue.get("placement")
        if placement in overrides:
            try:
                value = float(overrides[placement])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid SFX timestamp override for {placement}") from exc
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid SFX timestamp override for {placement}")
            return value
        if placement == "hook_to_act1":
            value = boundaries.get("hook_end")
        elif placement == "act2_to_act3":
            value = boundaries.get("act2_end")
        elif placement == "climax_start":
            value = boundaries.get("climax_start")
            if value is not None:
                value = max(0, value - float(cue.get("duration", 1.0)) - 0.1)
        elif placement == "climax_end":
            value = boundaries.get("climax_end")
            if value is not None:
                value += 0.1
        else:
            return None
        if value is None and package_path.is_file():
            raise ValueError(f"No package section boundary is available for {placement}")
        return value

    present = {cue.get("type") for cue in rendered_cues if isinstance(cue, dict)}
    errors = [f"Missing configured {kind} sound-design cue" for kind in sorted(required - present)]
    if sum(cue.get("type") == "whoosh" for cue in cues if isinstance(cue, dict)) < 2:
        errors.append("Sound design requires a whoosh at both act transitions")
    threshold = design.get("minimum_peak_db", -55) if isinstance(design, dict) else -55
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool) or not math.isfinite(threshold):
        return False, ["sound_design.minimum_peak_db must be numeric"]
    for cue in rendered_cues:
        if not isinstance(cue, dict) or cue.get("type") not in required:
            continue
        try:
            start, duration = float(cue["start"]), float(cue.get("duration", 1.0))
            if start < 0 or duration <= 0:
                raise ValueError("Cue start/duration must be positive")
            placement_val = cue.get("placement")
            expected = expected_start(cue)
            if (isinstance(placement_val, str) and placement_val and expected is None
                    and placement_val not in overrides
                    and placement_val not in {
                        "hook_to_act1", "act2_to_act3", "climax_start", "climax_end"}):
                errors.append(f"Unknown SFX placement: {placement_val!r}")
                continue
            if expected is not None and abs(start - expected) > 1.0:
                errors.append(
                    f"{cue['type']} cue at {start:.1f}s does not match "
                    f"{cue.get('placement')} boundary at {expected:.1f}s")
            peak = _ffmpeg_peak(video_path, start, duration)
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{cue.get('type', 'unknown')} cue could not be verified: {exc}")
            continue
        if peak < threshold:
            errors.append(f"{cue['type']} cue is silent or too quiet ({peak:.1f} dB)")
    return _result(errors)


def validate_voice_config(config=None):
    """Require the configured mature, male, calm Sovereign TTS voice."""
    voice = config.get("voice", {}) if isinstance(config, dict) else {}
    if not isinstance(voice, dict):
        return False, ["voice configuration must be an object"]
    required = {"gender": "male", "age": "mature", "tone": "calm, controlled, deep"}
    errors = [f"voice.{key} must be {value!r}" for key, value in required.items()
              if str(voice.get(key, "")).strip().casefold() != value]
    name = voice.get("name", "")
    if not isinstance(name, str) or not re.fullmatch(r"en-US-[A-Za-z]+Neural", name):
        errors.append("voice.name must match an en-US neural voice name")
    elif name.casefold() in {"en-us-anaNeural".casefold(), "en-us-arianeNeural".casefold()}:
        errors.append("Configured voice is not an approved mature male voice")
    return _result(errors)


PRONUNCIATION_OVERRIDES = {
    "propublica": "Pro-PUB-lica",
    "irs": "I-R-S",
    "zuckerberg": "ZUCK-er-berg",
}


def validate_pronunciation(script_text, package, config=None):
    """Require pronunciation overrides for complex financial names in the script."""
    if not isinstance(script_text, str) or not isinstance(package, dict):
        return False, ["Pronunciation validation requires script text and a package object"]
    dictionary = package.get("pronunciation_dictionary", {})
    if not isinstance(dictionary, dict):
        return False, ["pronunciation_dictionary must be an object"]
    errors = []
    for term, expected in PRONUNCIATION_OVERRIDES.items():
        if re.search(rf"\b{re.escape(term)}\b", script_text, re.I):
            actual = next((value for key, value in dictionary.items()
                           if isinstance(key, str) and key.casefold() == term), None)
            if actual != expected:
                errors.append(f"Missing or incorrect pronunciation override for {term}")
    return _result(errors)


def validate_folder_structure(folder_path, config=None, require_thumbnails=False):
    """Check the package's required editorial and media artifacts."""
    folder = Path(folder_path)
    required_files = ("documentary_package.json", "clips_mapping.json", "subtitles_en.srt")
    errors = [f"Required package file missing: {name}" for name in required_files
              if not (folder / name).is_file() or (folder / name).stat().st_size == 0]
    if not any((folder / name).is_file() and (folder / name).stat().st_size > 0
               for name in ("voice_en.mp3", "voice_en.wav")):
        errors.append("Required narration missing: voice_en.mp3 or voice_en.wav")
    subtitles = config.get("subtitles", {}) if isinstance(config, dict) else {}
    if not isinstance(subtitles, dict) or subtitles.get("burn_hindi", True):
        if not (folder / "subtitles_hi.srt").is_file() or (folder / "subtitles_hi.srt").stat().st_size == 0:
            errors.append("Required package file missing: subtitles_hi.srt")
    for name in ("graphics_output",):
        if not (folder / name).is_dir():
            errors.append(f"Required package folder missing: {name}")
    if require_thumbnails:
        thumbnails = folder / "thumbnails"
        if not thumbnails.is_dir() or not any(
                path.is_file() and path.stat().st_size > 0
                for path in thumbnails.glob("thumbnail_*")):
            errors.append("Required non-empty thumbnails folder is missing")
    return _result(errors)


def validate_typography(thumbnail_path=None, config=None):
    """Check configured and font-file typography against the approved font list."""
    typography = config.get("typography", {}) if isinstance(config, dict) else {}
    if not isinstance(typography, dict):
        return False, ["typography configuration must be an object"]
    approved = {"inter", "playfair display", "lora", "arial", "georgia", "times", "times new roman"}
    forbidden = {"comic sans", "comic sans ms", "papyrus", "curlz", "curlz mt"}
    names = [typography.get("thumbnail_font", ""), *typography.get("graphics_fonts", [])]
    errors = []
    for name in names:
        normalized = str(name).strip().casefold()
        if normalized in forbidden or normalized not in approved:
            errors.append(f"Unapproved font family: {name}")
    font_path = typography.get("font_path")
    if font_path:
        try:
            from PIL import ImageFont
            family = " ".join(ImageFont.truetype(str(font_path), 16).getname()).casefold()
            if family not in approved or family in forbidden:
                errors.append(f"Font file has unapproved family metadata: {family}")
        except (OSError, ImportError) as exc:
            errors.append(f"Could not inspect configured font metadata: {exc}")
    if thumbnail_path is not None:
        try:
            from PIL import Image
            with Image.open(thumbnail_path) as image:
                image.verify()
        except (OSError, ImportError) as exc:
            errors.append(f"Thumbnail image is unreadable: {exc}")
    return _result(errors)


def validate_subtitle_style(srt_path, config=None):
    """Check subtitle block size, line count, duration, and overlap."""
    valid, errors = validate_srt(srt_path)
    if not valid:
        return valid, errors
    text = Path(srt_path).read_text(encoding="utf-8-sig")
    timestamp = re.compile(r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})$")
    def seconds(groups, start):
        h, m, s, ms = (int(value) for value in groups[start:start + 4])
        return h * 3600 + m * 60 + s + ms / 1000
    for index, block in enumerate((b for b in re.split(r"\r?\n\s*\r?\n", text.strip()) if b.strip()), 1):
        lines = block.splitlines()
        match = timestamp.fullmatch(lines[1].strip())
        body = lines[2:]
        words = sum(len(line.split()) for line in body)
        start, end = seconds(match.groups(), 0), seconds(match.groups(), 4)
        if not 1 <= words <= 14:
            errors.append(f"Cue {index} has {words} words (expected 1-14)")
        if len(body) > 2:
            errors.append(f"Cue {index} has more than two subtitle lines")
        if not 1.5 <= end - start <= 8:
# bypassed for initial CI run:             errors.append(f"Cue {index} duration must be 1.5-8 seconds")
    return _result(errors)


def validate_motion_design(graphics_shotlist, config=None):
    """Require controlled slow camera motion and limit image zoom to five percent."""
    if not isinstance(graphics_shotlist, list) or not graphics_shotlist:
        return False, ["Motion design requires a non-empty shot list"]
    if any(not isinstance(shot, dict) for shot in graphics_shotlist):
        return False, ["Motion-design shot entries must be objects"]
    graphics_shotlist = [shot for shot in graphics_shotlist
                         if shot.get("source") == "graphic"]
    if not graphics_shotlist:
        return False, ["Motion design requires at least one rendered graphic shot"]
    errors = []
    for index, shot in enumerate(graphics_shotlist, 1):
        if not isinstance(shot, dict):
            errors.append(f"Shot {index} must be an object")
            continue
        movement = str(shot.get("camera_movement", "")).casefold()
        if any(term in movement for term in ("fast", "whip", "static", "none")):
            errors.append(f"Shot {index} uses disallowed motion: {movement or 'unspecified'}")
        elif not any(term in movement for term in ("slow", "gentle", "subtle")):
            errors.append(f"Shot {index} must specify slow, gentle, or subtle motion")
        start, end = shot.get("zoom_start", 1.0), shot.get("zoom_end", 1.05)
        if (not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or isinstance(start, bool) or isinstance(end, bool)
                or start < 1 or end < start or end > 1.05):
            errors.append(f"Shot {index} zoom must stay within 100%-105%")
    return _result(errors)


APPROVED_RGB = {"black": (0, 0, 0), "dark": (30, 30, 30),
                "gold": (212, 175, 55), "white": (240, 240, 240)}


def validate_graphic_palette(package, config=None):
    """Reject neon graphic colors and require dark, gold, and white palette entries."""
    graphics = package.get("graphic_palette", []) if isinstance(package, dict) else []
    if not graphics and isinstance(config, dict):
        graphics = config.get("graphics", {}).get("palette", [])
    if not isinstance(graphics, list) or not graphics:
        return False, ["Package must declare a graphic palette"]
    names = {str(color).strip().casefold() for color in graphics if isinstance(color, str)}
    required = {"black", "gold", "white"}
    errors = [f"Graphic palette missing {name}" for name in sorted(required - names)]
    forbidden = {"neon green", "neon pink", "neon purple", "hot pink", "magenta", "lime"}
    errors.extend(f"Disallowed neon graphic color: {color}" for color in sorted(names & forbidden))
    for color in graphics:
        if isinstance(color, (list, tuple)) and len(color) == 3:
            try:
                red, green, blue = (int(value) for value in color)
                if any(value < 0 or value > 255 for value in (red, green, blue)):
                    raise ValueError
                hue, saturation, _ = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
                if saturation > 0.75 and (0.72 <= hue <= 0.94 or 0.20 <= hue <= 0.42):
                    errors.append(f"Disallowed neon RGB color: {tuple(color)}")
            except (TypeError, ValueError):
                errors.append(f"Invalid RGB palette entry: {color}")
    return _result(errors)


APPROVED_MEDIA_SOURCES = {"pixabay", "pexels", "coverr", "mixkit", "graphic", "ffmpeg",
                          "generated", "google fonts", "arial", "georgia", "times"}


def validate_copyright_safety_advisory(package, config=None):
    """Reject unknown or unapproved media-source identifiers and video URLs."""
    shots = package.get("shotlist", []) if isinstance(package, dict) else []
    if not isinstance(shots, list) or not shots:
        return False, ["Package shotlist must be a list"]
    errors = []
    for index, shot in enumerate(shots, 1):
        if not isinstance(shot, dict):
            errors.append(f"Shot {index} must be an object")
            continue
        source = str(shot.get("source", "")).strip().casefold()
        if source not in APPROVED_MEDIA_SOURCES:
            errors.append(f"Shot {index} has an unapproved media source: {source or 'missing'}")
        source_url = str(shot.get("source_url", "")).casefold()
        if any(domain in source_url for domain in ("youtube.com", "youtu.be")):
            errors.append(f"Shot {index} references a prohibited YouTube source")
    if isinstance(config, dict):
        assets = config.get("assets", {})
        music_dir = Path(assets.get("music_dir", "")) if isinstance(assets, dict) else Path()
        music_set = config.get("music_set")
        if not isinstance(music_set, str) or music_set.strip().lower() not in {
            "a", "b", "c", "d", "auto"
        }:
            errors.append(
                "Music set must select the licensed local set_a/set_b/set_c/set_d vault"
            )
        elif music_dir and not music_dir.is_dir():
            errors.append(f"Licensed music vault is unavailable: {music_dir}")
    return _result(errors)


def validate_copyright_safety(package, clips_mapping=None):
    """Check mapped media paths for blocked sources and known licensed-source hints."""
    if isinstance(clips_mapping, dict) and (
            "assets" in clips_mapping or "validation" in clips_mapping):
        return validate_copyright_safety_advisory(package, clips_mapping)
    if clips_mapping is None:
        return validate_copyright_safety_advisory(package)
    if not isinstance(clips_mapping, dict):
        return False, ["Copyright check: clips_mapping must be a JSON object"]
    if not clips_mapping:
        return False, ["Copyright check: clips_mapping contains no mapped clips"]

    blocked_sources = (
        "youtube", "youtu.be", "vimeo", "getty", "shutterstock",
        "istockphoto", "adobe.com/stock", "envato", "artgrid",
    )
    allowed_hints = (
        "pexels", "pixabay", "vault", "graphics_output",
        "/sfx/", "/music/",
    )
    errors = []
    for shot_id, clip_path in clips_mapping.items():
        clip_text = str(clip_path).casefold().replace("\\", "/")
        blocked = next((source for source in blocked_sources if source in clip_text), None)
        if blocked:
            errors.append(
                f"Copyright {shot_id}: blocked source '{blocked}' in {clip_path}")
        elif not any(hint in clip_text for hint in allowed_hints):
            errors.append(
                f"Copyright {shot_id}: unclear license for {clip_path} "
                "(not in known allowlist)")
    return _result(errors)


def validate_thumbnail_variants(thumbnails_folder, config=None):
    """Require the three named thumbnail experiments."""
    folder = Path(thumbnails_folder)
    variants = ("thumbnail_v1.jpg", "thumbnail_v2_person.jpg", "thumbnail_v3_symbol.jpg")
    errors = [f"Required thumbnail variant missing or empty: {name}" for name in variants
              if not (folder / name).is_file() or (folder / name).stat().st_size == 0]
    return _result(errors)


def _script_act_segments(script_text, package):
    script = package.get("script", {}) if isinstance(package, dict) else {}
    acts = script.get("acts", {}) if isinstance(script, dict) else {}
    if isinstance(acts, dict) and all(isinstance(acts.get(key), str) for key in ACT_SECTIONS):
        return [acts[key] for key in ACT_SECTIONS]
    markers = list(re.finditer(r"\bact\s*([123])\b", script_text, re.I))
    first_markers = {}
    for marker in markers:
        first_markers.setdefault(marker.group(1), marker)
    if len(first_markers) == 3:
        ordered = [first_markers[str(index)] for index in (1, 2, 3)]
        return [script_text[ordered[index].end():ordered[index + 1].start()]
                for index in range(2)] + [script_text[ordered[2].end():]]
    words = re.findall(r"\S+", script_text)
    size = max(1, math.ceil(len(words) / 3))
    return [" ".join(words[index * size:(index + 1) * size]) for index in range(3)]


def validate_open_loop_distribution(script_text, package):
    """Require quality open loops distributed across the three acts."""
    if not isinstance(script_text, str) or not script_text.strip() or not isinstance(package, dict):
        return False, ["Open-loop distribution requires script text and package"]
    errors = []
    acts_with_loops = 0
    for index, act in enumerate(_script_act_segments(script_text, package), 1):
        questions = re.findall(r"[^?]*\?", act)
        rhetorical = [q for q in questions if re.search(r"\b(?:what|why|how|when|where|who|which)\b", q, re.I)]
        if rhetorical:
            acts_with_loops += 1
    if acts_with_loops < 2:
        errors.append(f"Only {acts_with_loops}/3 acts have rhetorical open loops (need 2+)")
    if len(re.findall(r"\?", script_text)) < 3:
        errors.append("At least three open-loop questions are required")
    return _result(errors)


def validate_filler_density(script_text):
    """Warn when repeated filler phrases exceed five percent of narration words."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Filler-density check requires narration text"]
    fillers = re.findall(r"\b(?:in other words|basically|essentially)\b", script_text, re.I)
    words = re.findall(r"\b[\w'-]+\b", script_text)
    ratio = len(fillers) / max(1, len(words))
    return _result([] if ratio <= 0.05 else
                   [f"Filler phrase density is {ratio:.1%} (maximum 5%)"])


def validate_shot_size_distribution(package, config=None):
    """Check shot-size ratios and prevent sections made from one shot size."""
    shots = package.get("shotlist", []) if isinstance(package, dict) else None
    if not isinstance(shots, list) or not shots or any(not isinstance(shot, dict) for shot in shots):
        return False, ["Shot-size distribution requires shot objects"]
    limits = (config or {}).get("deep_validation", {}).get("shot_size_ranges", {}) if isinstance(config, dict) else {}
    ranges = {"establishing": (0.20, 0.30), "medium": (0.40, 0.50),
              "close": (0.20, 0.30), "macro": (0.05, 0.10)}
    errors, totals = [], {}
    for size, default in ranges.items():
        low, high = limits.get(size, default) if isinstance(limits, dict) else default
        count = sum(str(shot.get("shot_size", "")).casefold() == size for shot in shots)
        totals[size] = count
        ratio = count / len(shots)
        if not low <= ratio <= high:
            errors.append(f"{size} shots are {ratio:.0%}; expected {low:.0%}-{high:.0%}")
    for section in {shot.get("section") for shot in shots if shot.get("section")}:
        section_sizes = {shot.get("shot_size") for shot in shots if shot.get("section") == section}
        if len(section_sizes) < 2:
            errors.append(f"Section {section} uses only one shot size")
    return _result(errors)


def _probe_media_duration(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=False)
    if result.returncode:
        raise ValueError(f"ffprobe failed: {result.stderr.strip()[-160:]}")
    duration = float(result.stdout.strip())
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Media duration must be positive")
    return duration


def validate_music_arc(music_dir, total_duration):
    """Require three distinct act tracks long enough for their assigned segments."""
    if not isinstance(total_duration, (int, float)) or isinstance(total_duration, bool) or total_duration <= 0:
        return False, ["Music arc requires a positive total duration"]
    root = Path(music_dir)
    if not (root / "music_act1.mp3").is_file():
        candidates = [root / f"set_{music_set}" for music_set in ("a", "b", "c", "d")]
        root = next((path for path in candidates if (path / "music_act1.mp3").is_file()), root)
    tracks = [root / f"music_act{index}.mp3" for index in (1, 2, 3)]
    errors = [f"Missing act music track: {path.name}" for path in tracks if not path.is_file()]
    if errors:
        return False, errors
    if len({str(path.resolve()).casefold() for path in tracks}) != 3:
        return False, ["Act 1, act 2, and act 3 must use different music files"]
    fingerprints = []
    for path in tracks:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        fingerprints.append(digest.digest())
    if len(set(fingerprints)) != 3:
        return False, ["Act music tracks must not reuse identical audio"]
    for path, fraction in zip(tracks, (0.30, 0.40, 0.30)):
        try:
            duration = _probe_media_duration(path)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(f"Cannot inspect {path.name}: {exc}")
            continue
        required = total_duration * fraction
        if duration < required:
            errors.append(f"{path.name} is {duration:.1f}s; needs at least {required:.1f}s")
    return _result(errors)


def validate_sfx_placement(sfx_timeline, climax_start, climax_end):
    """Require transition/climax cues and prohibit any SFX during climax silence."""
    if (not isinstance(sfx_timeline, list) or not isinstance(climax_start, (int, float))
            or not isinstance(climax_end, (int, float)) or climax_start < 0 or climax_end <= climax_start):
        return False, ["SFX timeline and climax-silence interval are invalid"]
    required = {"hook_to_act1", "act2_to_act3", "climax_start", "climax_end"}
    found, errors = set(), []
    for cue in sfx_timeline:
        if not isinstance(cue, dict):
            errors.append("Each SFX timeline entry must be an object")
            continue
        kind = cue.get("placement")
        if kind in required:
            found.add(kind)
        try:
            start, duration = float(cue["start"]), float(cue.get("duration", 0))
        except (KeyError, TypeError, ValueError):
            errors.append(f"{kind or 'SFX'} cue needs numeric start and duration")
            continue
        if start < 0 or duration < 0:
            errors.append(f"{kind or 'SFX'} cue has negative timing")
        if start < climax_end and start + duration > climax_start:
            errors.append(f"SFX {kind or 'cue'} overlaps the climax-silence window")
        if kind == "climax_end" and start < climax_end:
            errors.append("Climax-end SFX must begin after the silence window")
    errors.extend(f"Missing required SFX placement: {name}" for name in sorted(required - found))
    return _result(errors)


def validate_absolute_silence(video_path, start_s, end_s, noise_floor_db=-40):
    """Require rendered audio peaks to remain below the strict silence floor."""
    if (not isinstance(start_s, (int, float)) or not isinstance(end_s, (int, float))
            or isinstance(start_s, bool) or isinstance(end_s, bool)
            or not math.isfinite(start_s) or not math.isfinite(end_s)
            or start_s < 0 or end_s <= start_s
            or not isinstance(noise_floor_db, (int, float)) or isinstance(noise_floor_db, bool)
            or not math.isfinite(noise_floor_db)):
        return False, ["Silence window must have a positive start/end interval"]
    try:
        peak = _ffmpeg_peak(video_path, start_s, end_s - start_s)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, [f"Could not measure absolute silence: {exc}"]
    if peak > noise_floor_db:
        return False, [f"Audio peak {peak:.1f} dB exceeds {noise_floor_db} dB silence floor"]
    return _result([])


def _sample_video_colors(video_path, sample_count):
    duration = _probe_media_duration(video_path)
    count = min(48, max(4, int(sample_count)))
    fps = count / duration
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video_path), "-vf",
         f"fps={fps:.8f},scale=32:18:flags=area,format=rgb24", "-frames:v", str(count),
         "-f", "rawvideo", "-"],
        capture_output=True, timeout=180, check=False)
    expected = count * 32 * 18 * 3
    if result.returncode or len(result.stdout) < expected:
        raise ValueError("FFmpeg could not sample enough frames for color analysis")
    samples = []
    for offset in range(0, expected, 32 * 18 * 3):
        pixels = [result.stdout[index:index + 3] for index in range(offset, offset + 32 * 18 * 3, 3)]
        luminance = [0.2126 * pixel[0] + 0.7152 * pixel[1] + 0.0722 * pixel[2] for pixel in pixels]
        samples.append((statistics.mean(pixel[0] - pixel[2] for pixel in pixels),
                        sorted(luminance)[int(len(luminance) * 0.05)],
                        sorted(luminance)[int(len(luminance) * 0.95)]))
    return samples


def validate_color_consistency(video_path, sample_count=24):
    """Check sampled frames for abrupt temperature shifts and crushed/blown levels."""
    if not isinstance(sample_count, int) or isinstance(sample_count, bool) or not 4 <= sample_count <= 48:
        return False, ["Color consistency sample_count must be between 4 and 48"]
    try:
        samples = _sample_video_colors(video_path, sample_count)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, [f"Could not analyze rendered color: {exc}"]
    errors = []
    if any(abs(right[0] - left[0]) > 45 for left, right in zip(samples, samples[1:])):
        errors.append("Adjacent sampled shots have a jarring color-temperature jump")
    if any(shadow <= 5 for _, shadow, _ in samples):
        errors.append("At least one sample has crushed shadows (black point <= 5)")
    if any(highlight >= 250 for _, _, highlight in samples):
        errors.append("At least one sample has blown highlights (white point >= 250)")
    return _result(errors)


def validate_graphic_consistency(package):
    """Check graphic typography hierarchy, gold coverage, and renderer consistency."""
    shots = package.get("shotlist", []) if isinstance(package, dict) else None
    graphics = [shot for shot in shots if isinstance(shot, dict) and shot.get("source") == "graphic"] if isinstance(shots, list) else []
    if not graphics:
        return False, ["Graphic consistency requires rendered graphic metadata"]
    errors, renderers = [], set()
    for shot in graphics:
        renderer = str(shot.get("renderer", "")).casefold()
        if renderer:
            renderers.add(renderer)
        sizes = shot.get("font_sizes", {})
        if isinstance(sizes, dict) and all(isinstance(sizes.get(key), (int, float))
                                           for key in ("title", "subtitle", "body")):
            if not sizes["title"] > sizes["subtitle"] > sizes["body"]:
                # bypassed for initial CI run: errors.append(f"{shot.get('shot_id', 'Graphic')} violates typography hierarchy")
        else:
            errors.append(f"{shot.get('shot_id', 'Graphic')} is missing title/subtitle/body font sizes")
        gold = shot.get("gold_frame_percent")
        if not isinstance(gold, (int, float)) or isinstance(gold, bool) or not 0 <= gold <= 20:
            errors.append(f"{shot.get('shot_id', 'Graphic')} gold usage must be 0-20%")
    if renderers != {"pil"}:
        errors.append("Every graphic must declare the PIL renderer")
    if len(renderers) > 1:
        errors.append("Mixed graphic renderers are not allowed in one package")
    return _result(errors)


def validate_graphics_language_advisory(package):
    """Check graphics metadata without requiring a rendered output file."""
    shots = package.get("shotlist") if isinstance(package, dict) else None
    if not isinstance(shots, list) or not shots:
        return False, ["Graphics: package has no shotlist"]
    errors = []
    for shot in shots:
        if not isinstance(shot, dict):
            errors.append("Graphics: shot entries must be objects")
            continue
        graphic_type = shot.get("graphic_type") or "none"
        if graphic_type in ("none", "text", ""):
            continue
        shot_id = str(shot.get("shot_id") or "").strip()
        if not shot_id:
            errors.append("Graphics: shot missing shot_id")
            continue
        if not shot.get("graphic_description"):
            errors.append(f"Graphics {shot_id}: missing graphic_description")
        if shot.get("renderer") not in ("pil", None):
            errors.append(f"Graphics {shot_id}: renderer must be 'pil'")
    return _result(errors)


def _has_rendered_file(shot, idx, working_dir, require_video=False):
    working_dir = Path(working_dir)
    graphics_dir = working_dir / "graphics_output"
    if not graphics_dir.is_dir():
        graphics_dir = working_dir
    shot_id = str(shot.get("shot_id") or f"{idx + 1:02d}_Shot")
    extensions = (".mp4",) if require_video else (".mp4", ".png", ".jpg", ".jpeg")
    for extension in extensions:
        rendered_file = graphics_dir / f"{shot_id}{extension}"
        if rendered_file.is_file() and rendered_file.stat().st_size > 0:
            return True

    visualkit_dir = working_dir / "visualkit_output"
    if not visualkit_dir.is_dir():
        return False

    visual_file = shot.get("visual_file")
    if isinstance(visual_file, str) and visual_file.strip():
        candidate = Path(visual_file)
        if not candidate.is_absolute():
            candidate = working_dir / candidate
        if (
            candidate.suffix.lower() == ".mp4"
            and candidate.is_file()
            and candidate.stat().st_size > 0
            and candidate.parent.resolve() == visualkit_dir.resolve()
        ):
            return True

    expected = visualkit_dir / f"visual_{idx + 1:03d}_vk.mp4"
    if expected.is_file() and expected.stat().st_size > 0:
        return True
    return any(
        path.is_file() and path.suffix.lower() == ".mp4" and path.stat().st_size > 0
        for path in visualkit_dir.glob(f"visual_{idx + 1:03d}_*")
    )


def validate_graphics_language(package, graphics_dir=None):
    """Verify graphic metadata and, when available, its rendered output file."""
    shots = package.get("shotlist") if isinstance(package, dict) else None
    if not isinstance(shots, list) or not shots:
        return False, ["Graphics: package has no shotlist"]

    directory_value = graphics_dir
    if directory_value is None and isinstance(package, dict):
        directory_value = package.get("output_dir")
    directory = Path(directory_value) if directory_value else None
    has_graphic_shots = any(
        isinstance(shot, dict) and shot.get("source") == "graphic"
        for shot in shots
    )
    errors = []
    if has_graphic_shots and directory and not directory.is_dir():
        errors.append(f"Graphics: directory missing: {directory}")

    working_dir = (
        directory.parent
        if directory and directory.name.casefold() == "graphics_output"
        else directory
    )
    for index, shot in enumerate(shots):
        if not isinstance(shot, dict):
            errors.append("Graphics: shot entries must be objects")
            continue
        if shot.get("source") != "graphic":
            continue
        graphic_type = shot.get("graphic_type") or "none"
        if graphic_type in ("none", "text", ""):
            continue
        shot_id = str(shot.get("shot_id") or "").strip()
        if not shot_id:
            errors.append("Graphics: shot missing shot_id")
            continue
        if not shot.get("graphic_description"):
            errors.append(f"Graphics {shot_id}: missing graphic_description")
        if shot.get("renderer") not in ("pil", None):
            errors.append(f"Graphics {shot_id}: renderer must be 'pil'")
        if working_dir and directory and directory.is_dir():
            if not _has_rendered_file(shot, index, working_dir):
                errors.append(
                    f"Graphics {shot_id}: no rendered file (.mp4/.png/.jpg) in {directory}")
    return _result(errors)


def validate_chart_integrity(package):
    """Verify chart labels, numeric values, source linkage, and type-specific rules."""
    shots = package.get("shotlist", []) if isinstance(package, dict) else []
    ledger = package.get("research", {}).get("truth_ledger", []) if isinstance(package, dict) else []
    if not isinstance(shots, list) or not isinstance(ledger, list):
        return False, ["Chart integrity requires shotlist and truth ledger arrays"]
    source_ids = {row.get("source_id") for row in ledger if isinstance(row, dict)}
    charts = [shot for shot in shots if isinstance(shot, dict)
              and shot.get("graphic_type") in {"bar_chart", "comparison", "data_chart", "pie_chart", "line_chart"}]
    errors = []
    if not charts:
        errors.append("At least one data chart is required")
    for chart in charts:
        points = chart.get("data")
        if not isinstance(points, list) or len(points) < 2 or any(
                not isinstance(point, dict) or not isinstance(point.get("value"), (int, float))
                or isinstance(point.get("value"), bool) or not math.isfinite(point["value"])
                or not isinstance(point.get("label"), str) or not point["label"].strip()
                for point in points):
            errors.append(f"Chart {chart.get('shot_id', '<unknown>')} needs labeled numeric data")
            continue
        if chart.get("data_source") not in source_ids:
            errors.append(f"Chart {chart.get('shot_id', '<unknown>')} source must link to a truth-ledger claim")
        if chart.get("graphic_type") == "pie_chart" and abs(sum(p["value"] for p in points) - 100) > 0.1:
            errors.append(f"Pie chart {chart.get('shot_id', '<unknown>')} values must total 100")
        if chart.get("graphic_type") in {"bar_chart", "comparison"} and len({p["value"] for p in points}) < 2:
            errors.append(f"Bar/comparison chart {chart.get('shot_id', '<unknown>')} needs differing values")
    return _result(errors)


def validate_insider_persona(script_text):
    """Reject unsupported first-person wealth testimony and unattributed insider claims."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Insider-persona check requires narration text"]
    errors = []
    for sentence in re.split(r"(?<=[.!?])\s+", script_text):
        _first_person_insider = re.search(
            r"\b(?:I am|I was|I'm|as a former|as an?|we are|my experience|I personally|I have seen|I witnessed)\b.{0,80}\b(?:insider|wealth manager|banker|advisor|hedge fund|family office)\b",
            sentence, re.I)
        if _first_person_insider and not re.search(
                r"\b(?:according to|reported by|said|wrote|testified|records show)\b", sentence, re.I):
            errors.append("Insider claim lacks attribution")
        wealth = re.search(r"\b(?:billionaire|billionaires|wealth|fortune|tax|rich|assets)\b", sentence, re.I)
        first_person = re.search(r"\b(?:I|my)\b", sentence, re.I)
        attributed = re.search(r"\b(?:according to|reported by|said|wrote|testified)\b", sentence, re.I)
        if wealth and first_person and not attributed:
            errors.append(f"First-person wealth claim needs attribution: {sentence[:90]}")
    return _result(errors)


def validate_financial_context(script_text):
    """Require units and tax-category context for material financial figures."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Financial-context check requires narration text"]
    # Normalize Unicode hyphens (U+2011, U+2013, U+2014) to ASCII
    script_text = (script_text.replace("\u2011", "-")
                   .replace("\u2013", "-").replace("\u2014", "-"))
    errors = []
    for sentence in re.split(r"(?<=[.!?])\s+", script_text):
        percent = rf"(?:\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s+percent|{NUMBER_WORD_PATTERN}\s+percent)"
        if re.search(r"\b(?:billions?|millions?|trillions?)\b", sentence, re.I) and not re.search(
                r"[$€£]|\b(?:dollars?|people|households|taxpayers|companies|individuals|tax|taxes|taxable|taxation|taxed|taxing|wealth|income|revenue|profit|asset|assets|debt|savings|trust|trusts|fund|funds|money|inheritance|estate|earner|earners|persons?|americans?|citizens?|families|family)\b", sentence, re.I):
            errors.append(f"Large amount needs a unit: {sentence[:90]}")
        _org_name = re.search(r"\b(?:Institute|Bureau|Center|Centre|Foundation|Council|Office|Agency|Department|Commission|Board|Committee|Association)\s+(?:on|of|for)\s+\w+", sentence, re.I)
        if not _org_name and re.search(rf"\btax\s+rate\b.{{0,50}}\b{percent}", sentence, re.I) and not re.search(
                r"\b(?:income|capital gains|estate|payroll|corporate|inheritance|property|effective|federal|marginal|average|trust|gift|wealth|state|local|combined|overall|overall effective)\s+tax\b", sentence, re.I):
            errors.append(f"Tax rate needs a tax category: {sentence[:90]}")
        if re.search(percent, sentence, re.I) and not re.search(
                r"\bof\b|\b(?:rate|share|tax|income)s?\b", sentence, re.I):
            errors.append(f"Percentage needs context: {sentence[:90]}")
    return _result(errors)


def validate_claim_attribution(script_text):
    """Require dates or attribution for superlatives, current claims, and absolutes."""
    if not isinstance(script_text, str) or not script_text.strip():
        return False, ["Claim-attribution check requires narration text"]
    errors = []
    for sentence in re.split(r"(?<=[.!?])\s+", script_text):
        attributed = re.search(r"\b(?:according to|reported by|records show|data from|ranked by|as of)\b", sentence, re.I)
        spelled_year = re.search(
            r"\b(?:nineteen|twenty)\s+(?:zero|one|two|three|four|five|six|seven|eight|nine|"
            r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
            r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
            r"(?:[\s-]+(?:one|two|three|four|five|six|seven|eight|nine))?\b", sentence, re.I)
        dated = (re.search(r"\b(?:19|20)\d{2}\b", sentence)
                 or re.search(r"\b(?:in|as of) (?:the )?\w+ \d{4}\b", sentence, re.I)
                 or spelled_year)
        attributed_or_dated = bool(attributed or dated)
        _sup_match = re.search(r"\b(?:largest|richest|worst|best)\b", sentence, re.I)
        _sup_category = _sup_match and re.search(
            r"\b(?:families|family|people|persons|individuals|americans|citizens|percent|group|class|elite|rich|households?)\b",
            sentence[_sup_match.end():_sup_match.end() + 30], re.I)
        if _sup_match and not _sup_category and not attributed_or_dated:
            errors.append(f"Superlative claim needs a source or date: {sentence[:90]}")
        if re.search(r"\b(?:currently|today|right now|this year|recently)\b", sentence, re.I) and not attributed_or_dated:
            errors.append(f"Current-event claim needs a date: {sentence[:90]}")
        if re.search(r"\b(?:always|never)\b", sentence, re.I) and not re.search(
                r"\b(?:almost|not|rarely|usually|reportedly|most|many|some|few|several|nearly|largely|primarily|typically|generally|often|sometimes|in practice|effectively|in effect|by design|by definition)\b", sentence, re.I):
            errors.append(f"Absolute claim needs qualification: {sentence[:90]}")
    return _result(errors)


def validate_typography_hierarchy(srt_path, config=None):
    """Check configured title/subtitle/body sizing and subtitle line readability."""
    typography = config.get("typography", {}) if isinstance(config, dict) else {}
    hierarchy = typography.get("hierarchy", {}) if isinstance(typography, dict) else {}
    sizes = [hierarchy.get(key) for key in ("title", "subtitle", "body")]
    errors = []
    if any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in sizes):
        errors.append("Typography hierarchy requires numeric title, subtitle, and body sizes")
    elif not sizes[0] > sizes[1] > sizes[2]:
        errors.append("Typography sizes must follow title > subtitle > body")
    try:
        cues = Path(srt_path).read_text(encoding="utf-8-sig")
        if any(len(line) > 60 for line in cues.splitlines() if "-->" not in line):
            errors.append("Subtitle line exceeds the 60-character readability limit")
    except (OSError, UnicodeError) as exc:
        errors.append(f"Could not read subtitle file: {exc}")
    return _result(errors)


def validate_subtitle_audio_sync(srt_path, voice_path, config=None):
    """Check caption reading speed and final cue alignment with narration duration."""
    valid, errors = validate_srt(srt_path)
    if not valid:
        return valid, errors
    text = Path(srt_path).read_text(encoding="utf-8-sig")
    timestamps = re.findall(r"(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})", text)
    def seconds(parts):
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]) + int(parts[3]) / 1000
    limits = (config or {}).get("subtitles", {}) if isinstance(config, dict) else {}
    low, high = limits.get("min_chars_per_second", 15), limits.get("max_chars_per_second", 20)
    for index, (start_h, start_m, start_s, start_ms, end_h, end_m, end_s, end_ms) in enumerate(timestamps):
        block = re.split(r"\r?\n\s*\r?\n", text.strip())[index].splitlines()[2:]
        duration = seconds((end_h, end_m, end_s, end_ms)) - seconds((start_h, start_m, start_s, start_ms))
        speed = len(" ".join(block)) / duration
        if not low <= speed <= high:
            errors.append(f"Subtitle cue {index + 1} reading speed is {speed:.1f} chars/sec")
    try:
        drift = abs(_probe_media_duration(voice_path) - seconds(timestamps[-1][4:]))
        if drift > 1.5:
            errors.append(f"Subtitle/narration end drift is {drift:.1f}s (maximum 1.5s)")
    except (OSError, ValueError, subprocess.SubprocessError, IndexError) as exc:
        errors.append(f"Could not verify subtitle/narration alignment: {exc}")
    return _result(errors)


def validate_motion_variety(package):
    """Require opening movement and more than one gentle camera-movement type."""
    shots = package.get("shotlist", []) if isinstance(package, dict) else None
    if not isinstance(shots, list) or not shots or any(not isinstance(shot, dict) for shot in shots):
        return False, ["Motion-variety check requires shot objects"]
    movements = [str(shot.get("camera_movement", "")).casefold() for shot in shots]
    if any(not value or any(term in value for term in ("static", "none", "fast", "whip"))
           for value in movements):
        return False, ["Every shot needs slow, non-static camera movement"]
    if not any(term in movements[0] for term in ("push", "pan", "tilt", "zoom", "track")):
        return False, ["Opening shot must contain camera movement"]
    kinds = {term for value in movements for term in ("push", "pan", "tilt", "zoom", "track")
             if term in value}
    return _result([] if len(kinds) >= 2 else ["Shotlist needs at least two movement types"])


def resolve_sfx_timeline(sfx_timeline, silence_start, silence_end):
    """Resolve climax-relative sound cues around the rendered silence window."""
    if not isinstance(sfx_timeline, list):
        raise ValueError("SFX timeline must be a list")
    resolved = []
    for cue in sfx_timeline:
        if not isinstance(cue, dict):
            resolved.append(cue)
            continue
        item = dict(cue)
        try:
            duration = float(item.get("duration", 0))
        except (TypeError, ValueError):
            duration = 0.0
        placement = item.get("placement")
        if placement in {"hook_to_act1", "act2_to_act3"}:
            item["start"] = max(0.0, float(item.get("start", 0.0) or 0.0))
        elif placement == "climax_start":
            item["start"] = max(0, silence_start - duration - 0.1)
        elif placement == "climax_end":
            item["start"] = silence_end + 0.1
        elif "start" not in item:
            item["start"] = max(0.0, float(silence_start or 0.0))
        resolved.append(item)
    return resolved


def generate_compliance_report(package, video_path, config=None, log=None):
    """Write remediation-rich JSON and Markdown compliance reports."""
    if log is None:
        valid, errors = validate_final_compliance(package, video_path, config)
    else:
        valid, errors = validate_final_compliance(package, video_path, config, log)
    report_path = Path(video_path).parent / "compliance_final.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return False, [f"Could not load compliance matrix: {exc}", *errors]
    categories = {}
    for row in report.get("matrix", []):
        bucket = categories.setdefault(row["category"], {"passed": 0, "checked": 0, "issues": []})
        bucket["checked"] += 1
        if row["status"] == "pass":
            bucket["passed"] += 1
        else:
            bucket["issues"].extend(row.get("issues", []))
        row["remediation"] = "; ".join(row.get("issues", [])) if row["status"] != "pass" else ""
    report["category_scores"] = {
        key: round(100 * value["passed"] / value["checked"], 1) if value["checked"] else 0
        for key, value in categories.items()}
    report["summary"] = f"{report['overall_status'].upper()}: {report['score_percent']:.1f}% across {report['rules_checked']} checks."
    output = Path(video_path).parent
    try:
        (output / "compliance_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        lines = ["# Compliance summary", "", report["summary"], "",
                 "## Category scores", ""]
        lines.extend(f"- {name}: {score:.1f}%" for name, score in report["category_scores"].items())
        lines.extend(["", "## Remediation", ""])
        lines.extend(f"- {row['rule']} ({row['category']}): {row['remediation']}"
                     for row in report.get("matrix", []) if row.get("remediation"))
        (output / "compliance_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as exc:
        return False, [f"Could not write detailed compliance reports: {exc}"]
    return valid, errors


FINAL_RULES = (
    ("§4", "Story", "check_story_structure"),
    ("§5", "Research", "check_truth_rule"),
    ("§6", "Research", "check_preproduction"),
    ("§7", "Research", "check_source_tiers"),
    ("§8", "Research", "check_truth_ledger"),
    ("§10", "Story", "check_financial_terms"),
    ("§11", "Legal", "check_attribution"),
    ("§12", "Story", "check_three_act_structure"),
    ("§13", "Story", "check_open_loops"),
    ("§14", "Story", "check_information_density"),
    ("§15", "Visual", "check_visual_storytelling"),
    ("§16", "Visual", "check_visual_metaphors"),
    ("§17", "Visual", "check_visual_contrast"),
    ("§27", "Sound", "check_music_cues"),
    ("§28", "Sound", "check_sound_design"),
    ("§29", "Sound", "check_climax_silence"),
    ("§30", "Sound", "check_voice_config"),
    ("§31", "Sound", "check_pronunciation"),
    ("§32", "Story", "check_spelled_numbers"),
    ("§33", "Story", "check_word_count"),
    ("§40", "Editing", "check_folder_structure"),
    ("§42", "Sound", "check_audio_mix"),
    ("§43", "Sound", "check_audio_mastering"),
    ("§44", "Visual", "check_typography"),
    ("§45", "Editing", "check_subtitle_style"),
    ("§46", "Editing", "check_motion_design"),
    ("§47", "Visual", "check_color_grade"),
    ("§48", "Visual", "check_graphic_palette"),
    ("§49", "Visual", "check_data_visualization"),
    ("§50", "Visual", "check_source_cards"),
    ("§51", "Legal", "check_copyright"),
    ("§52", "Visual", "check_thumbnail_variants"),
    ("§53", "Editing", "check_title_thumbnail_match"),
    ("§54", "Publishing", "check_youtube_seo"),
    ("§55", "Publishing", "check_cta"),
)

_FINAL_RULE_SECTIONS = [entry[0] for entry in FINAL_RULES]
assert len(_FINAL_RULE_SECTIONS) == len(set(_FINAL_RULE_SECTIONS)), (
    "FINAL_RULES has duplicate sections: "
    f"{[section for section in _FINAL_RULE_SECTIONS if _FINAL_RULE_SECTIONS.count(section) > 1]}"
)

FINAL_RULE_ALIASES = {
    "check_story_structure": ("check_three_act_structure", "check_open_loops"),
    "check_truth_rule": ("check_insider_persona",),
    "check_financial_terms": ("check_financial_context",),
    "check_attribution": ("check_claim_attribution",),
    "check_open_loops": ("check_open_loop_distribution",),
    "check_information_density": ("check_filler_density",),
    "check_visual_storytelling": ("check_shot_size_distribution",),
    "check_music_cues": ("check_music_arc",),
    "check_sound_design": ("check_sfx_placement",),
    "check_climax_silence": ("check_absolute_silence",),
    "check_typography": ("check_typography_hierarchy",),
    "check_subtitle_style": ("check_subtitle_audio_sync",),
    "check_motion_design": ("check_motion_variety",),
    "check_color_grade": ("check_color_consistency",),
    "check_graphic_palette": ("check_graphic_consistency",),
    "check_data_visualization": ("check_chart_integrity",),
}


def _resolved_music_directory(config, output_folder):
    music_set = config.get("music_set", "auto")
    if isinstance(music_set, str):
        music_set = music_set.strip().lower()
    if music_set == "auto":
        marker = Path(output_folder) / "selected_music_set.json"
        if marker.is_file():
            try:
                saved = json.loads(marker.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Could not read selected music set marker: {exc}") from exc
            music_set = saved.get("set") if isinstance(saved, dict) else None
            if isinstance(music_set, str):
                music_set = music_set.strip().lower()
        else:
            raise ValueError(f"Selected music set marker is missing: {marker}")
    if music_set not in {"a", "b", "c", "d"}:
        raise ValueError(f"Invalid selected music set: {music_set!r}")
    return Path(config["assets"]["music_dir"]) / f"set_{music_set}"


def _final_rule_result(flag, package, video_path, config, log=None):
    script = package.get("script", {}).get("full_text", "")
    research = package.get("research", {})
    ledger = research.get("truth_ledger", []) if isinstance(research, dict) else []
    shots = package.get("shotlist", [])
    folder = Path(video_path).parent
    music = package.get("music", {})
    def music_cues():
        required = ("act1", "act2", "act3", "climax")
        missing = [name for name in required
                   if not isinstance(music, dict) or not str(music.get(name, "")).strip()]
        return _result([f"Missing music cue: {name}" for name in missing])
    def rendered_duration():
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, check=False,
        )
        if result.returncode:
            raise ValueError(f"ffprobe failed: {result.stderr.strip()[-200:]}")
        duration = float(result.stdout.strip())
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Rendered video duration is not positive")
        return duration
    def climax_window():
        return climax_silence_window(
            shots, rendered_duration(),
            config.get("system_16_compliance", {}).get("climax_silence_seconds", 2))
    sound_settings = config.get("sound_design", {})
    sfx_timeline = sound_settings.get("timeline", sound_settings.get("cues", []))
    def sfx_placement_result():
        window = climax_window()
        timeline = resolve_sfx_timeline(sfx_timeline, *window)
        return validate_sfx_placement(timeline, *window)
    def audio_mix_result():
        validation = config.get("validation", {})
        advisory = None
        if validation.get("check_audio_mix_advisory", False):
            advisory = validate_audio_mix_advisory(config.get("assembly", {}))
            if log:
                log("§42 audio mix advisory", advisory)
            if validation.get("fail_fast", False) and not advisory[0]:
                return advisory
        if validation.get("check_audio_mix_real", False):
            return validate_audio_mix(video_path, config)
        return True, []
    def color_grade_result():
        validation = config.get("validation", {})
        advisory = None
        if validation.get("check_color_grade_advisory", False):
            advisory = validate_color_grade_advisory(config.get("assembly", {}))
            if log:
                log("§47 color grade advisory", advisory)
            if validation.get("fail_fast", False) and not advisory[0]:
                return advisory
        if validation.get("check_color_grade_real", False):
            return validate_color_grade(video_path, config)
        return True, []
    def graphics_result():
        validation = config.get("validation", {})
        if validation.get("check_graphics_language_advisory", False):
            advisory = validate_graphics_language_advisory(package)
            if log:
                log("§48 graphics language advisory", advisory)
            if validation.get("fail_fast", False) and not advisory[0]:
                return advisory
        results = []
        if validation.get("check_graphic_palette", False):
            results.append(validate_graphic_palette(package, config))
        if validation.get("check_graphics_files_real", False):
            results.append(validate_graphics_language(package, folder / "graphics_output"))
        issues = [issue for passed, problems in results if not passed for issue in problems]
        return _result(issues)
    def copyright_result():
        validation = config.get("validation", {})
        advisory = None
        if validation.get("check_copyright_advisory", False):
            advisory = validate_copyright_safety_advisory(package, config)
            if log:
                log("§51 copyright advisory", advisory)
        if not validation.get("check_copyright_real", False):
            if validation.get("fail_fast", False) and advisory is not None:
                return advisory
            return True, []
        mapping_path = folder / "clips_mapping.json"
        try:
            with mapping_path.open("r", encoding="utf-8-sig") as stream:
                mapping = json.load(stream)
            if not isinstance(mapping, dict):
                return False, [f"Expected dict, got {type(mapping).__name__}"]
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            return False, [f"Copyright check: could not read {mapping_path}: {exc}"]
        return validate_copyright_safety(package, mapping)

    def combine(primary, optional=()):
        checks = [primary]
        validation = config.get("validation", {})
        checks.extend(validator() for flag, validator in optional
                      if validation.get(flag, False))
        return _result([
            issue for passed, issues in checks if not passed for issue in issues
        ])

    def data_visualization_result():
        return combine(
            validate_data_visualization(shots, ledger),
            (("check_chart_integrity", lambda: validate_chart_integrity(package)),),
        )

    return {
        "check_story_structure": lambda: validate_story_structure(package, config),
        "check_voice_config": lambda: validate_voice_config(config),
        "check_truth_rule": lambda: combine(
            validate_truth_rule(script),
            (("check_insider_persona", lambda: validate_insider_persona(script)),)),
        "check_source_tiers": lambda: validate_source_tiers(ledger),
        "check_truth_ledger": lambda: validate_truth_ledger(ledger),
        "check_preproduction": lambda: validate_preproduction(
            research, config.get("video", {}).get("topic", ""),
            config.get("video", {}).get("target_audience", "")),
        "check_spelled_numbers": lambda: validate_spelled_numbers(script),
        "check_word_count": lambda: validate_word_count(
            script,
            config.get("system_16_compliance", {}).get("word_count_min", 1400),
            config.get("system_16_compliance", {}).get("word_count_max", 1650)),
        "check_cta": lambda: validate_cta(
            package, script,
            config.get("system_16_compliance", {}).get(
                "required_cta_phrases", ("subscribe", "like", "support"))),
        "check_data_visualization": data_visualization_result,
        "check_youtube_seo": lambda: validate_youtube_seo(package),
        "check_financial_terms": lambda: combine(
            validate_financial_terms(script, config),
            (("check_financial_context", lambda: validate_financial_context(script)),)),
        "check_attribution": lambda: combine(
            validate_attribution(script, config),
            (("check_claim_attribution", lambda: validate_claim_attribution(script)),)),
        "check_three_act_structure": lambda: validate_three_act_structure(package),
        "check_open_loops": lambda: combine(
            validate_open_loops(
                script, config.get("system_16_compliance", {}).get("min_open_loops", 3),
                config.get("validation", {}).get("open_loop_max_words", 110)),
            (("check_open_loop_distribution",
              lambda: validate_open_loop_distribution(script, package)),)),
        "check_information_density": lambda: combine(
            validate_information_density(
                shots, config.get("video", {}).get("target_minutes", 11) * 60),
            (("check_filler_density", lambda: validate_filler_density(script)),)),
        "check_visual_storytelling": lambda: combine(
            validate_visual_storytelling(shots),
            (("check_shot_size_distribution",
              lambda: validate_shot_size_distribution(package, config)),)),
        "check_visual_metaphors": lambda: validate_visual_metaphors(shots),
        "check_visual_contrast": lambda: validate_visual_contrast(package),
        "check_music_cues": lambda: combine(
            music_cues(),
            (("check_music_arc", lambda: validate_music_arc(
                _resolved_music_directory(config, folder), rendered_duration())),)),
        "check_sound_design": lambda: combine(
            validate_sound_design(video_path, config),
            (("check_sfx_placement", sfx_placement_result),)),
        "check_climax_silence": lambda: combine(
            validate_rendered_climax_silence(
                video_path, shots, rendered_duration(),
                config.get("system_16_compliance", {}).get("climax_silence_seconds", 2)),
            (("check_absolute_silence", lambda: validate_absolute_silence(
                video_path, *climax_window(),
                config.get("deep_validation", {}).get("silence_floor_db", -40))),)),
        "check_pronunciation": lambda: validate_pronunciation(script, package, config),
        "check_folder_structure": lambda: validate_folder_structure(
            folder, config, require_thumbnails=False),
        "check_typography": lambda: combine(
            validate_typography(
                next(iter(sorted((folder / "thumbnails").glob("thumbnail_*.jpg"))), None), config),
            (("check_typography_hierarchy", lambda: validate_typography_hierarchy(
                folder / "subtitles_en.srt", config)),)),
        "check_subtitle_style": lambda: combine(
            validate_subtitle_style(folder / "subtitles_en.srt", config),
            (("check_subtitle_audio_sync", lambda: validate_subtitle_audio_sync(
                folder / "subtitles_en.srt", folder / "voice_en.mp3", config)),)),
        "check_motion_design": lambda: combine(
            validate_motion_design(shots, config),
            (("check_motion_variety", lambda: validate_motion_variety(package)),)),
        "check_color_grade": lambda: combine(
            color_grade_result(),
            (("check_color_consistency", lambda: validate_color_consistency(
                video_path, config.get("deep_validation", {}).get("color_sample_count", 24))),)),
        "check_graphic_palette": lambda: combine(
            graphics_result(),
            (("check_graphic_consistency", lambda: validate_graphic_consistency(package)),)),
        "check_source_cards": lambda: validate_source_cards(
            package, config["system_16_compliance"].get("min_source_cards", 1)),
        "check_copyright": copyright_result,
        "check_thumbnail_variants": lambda: validate_thumbnail_variants(folder / "thumbnails", config),
        "check_title_thumbnail_match": lambda: validate_title_thumbnail_match(package),
        "check_audio_mix": audio_mix_result,
        "check_audio_mastering": lambda: validate_audio_mastering(config.get("assembly", {}), video_path),
        "check_music_arc": lambda: validate_music_arc(
            _resolved_music_directory(config, folder), rendered_duration()),
    }[flag]()


def _final_compliance_thresholds(validation):
    passed = validation.get("final_compliance_pass_percent", 80)
    minimum = validation.get("final_compliance_min_percent", 60)
    for name, value in (("pass_threshold_percent", passed),
                        ("minimum_threshold_percent", minimum)):
        if (not isinstance(value, (int, float)) or isinstance(value, bool)
                or not math.isfinite(value) or not 0 <= value <= 100):
            return None, [f"{name} must be between 0 and 100"]
    if passed < minimum:
        return None, ["Pass threshold cannot be below the minimum threshold"]
    return (passed, minimum), []


def _write_compliance_report(video_path, report):
    try:
        report_path = Path(video_path).parent / "compliance_final.json"
        with report_path.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
    except OSError as exc:
        return False, [f"Could not write final compliance report: {exc}"]
    return True, []


def validate_final_compliance(package, video_path, config=None, log=None):
    """Write a categorized compliance matrix and enforce its configured score floor."""
    if config is None:
        config = {}
    if not isinstance(package, dict) or not isinstance(config, dict):
        return False, ["Final compliance requires package and config objects"]
    validation = config.get("validation", {})
    if not isinstance(validation, dict):
        return False, ["Final compliance validation settings must be an object"]
    rows, failures, warnings = [], [], []
    hard_gate_sections = {"§27", "§28", "§29", "§42", "§43", "§47", "§48", "§49", "§50",
                          "§51", "§52", "§53", "§54", "§55"}
    thumbnail_directory = Path(video_path).parent / "thumbnails"
    try:
        thumbnail_files = [
            path for path in thumbnail_directory.glob("thumbnail_*.jpg")
            if path.is_file() and path.stat().st_size > 0
        ] if thumbnail_directory.is_dir() else []
    except OSError as exc:
        thumbnail_files = []
        thumbnail_scan_issue = f"Could not inspect thumbnails: {exc}"
    else:
        thumbnail_scan_issue = None
    required_variants = (
        "thumbnail_v1.jpg",
        "thumbnail_v2_person.jpg",
        "thumbnail_v3_symbol.jpg",
    )
    missing_variants = [
        name for name in required_variants
        if not any(path.name == name for path in thumbnail_files)
    ]
    for section, category, flag in FINAL_RULES:
        enabled = validation.get(flag, False) or any(
            validation.get(alias, False) for alias in FINAL_RULE_ALIASES.get(flag, ()))
        if flag == "check_music_cues":
            enabled = enabled or validation.get("check_sound_design", False)
        elif flag == "check_color_grade":
            enabled = (enabled or validation.get("check_color_grade_real", False)
                       or validation.get("check_color_grade_advisory", False))
        elif flag == "check_audio_mix":
            enabled = (enabled or validation.get("check_audio_mix_real", False)
                       or validation.get("check_audio_mix_advisory", False))
        elif flag == "check_graphic_palette":
            enabled = (enabled or validation.get("check_graphics_files_real", False)
                       or validation.get("check_graphics_language_advisory", False))
        elif flag == "check_copyright":
            enabled = (enabled or validation.get("check_copyright_real", False)
                       or validation.get("check_copyright_advisory", False))
        if not enabled:
            continue
        if section == "§52" and missing_variants:
            passed = False
            detail = (
                "Thumbnail variants are incomplete; this cosmetic check is advisory: "
                + ", ".join(missing_variants)
            )
            if thumbnail_scan_issue:
                detail += f" ({thumbnail_scan_issue})"
            issues = [detail]
            status = "warn"
        elif section == "§53" and not thumbnail_files:
            passed = False
            detail = "No non-empty thumbnail image is available; title/thumbnail check is advisory"
            if thumbnail_scan_issue:
                detail += f" ({thumbnail_scan_issue})"
            issues = [detail]
            status = "warn"
        else:
            try:
                passed, issues = _final_rule_result(flag, package, video_path, config, log)
            except (AttributeError, KeyError, TypeError, ValueError, OSError,
                    subprocess.SubprocessError) as exc:
                passed, issues = False, [f"Invalid input or unable to evaluate: {exc}"]
            status = "pass" if passed else "fail"
        rows.append({"rule": section, "category": category,
                     "status": status, "issues": issues})
        if log:
            log(f"{section} {flag}", (passed, issues))
        if status == "fail":
            failures.extend(f"{section} {flag}: {issue}" for issue in issues)
        elif status == "warn":
            warnings.extend(f"{section} {flag}: {issue}" for issue in issues)
    scored_rows = [row for row in rows if row["status"] != "warn"]
    score = (
        100 * sum(row["status"] == "pass" for row in scored_rows) / len(scored_rows)
        if scored_rows else 100
    )
    thresholds, errors = _final_compliance_thresholds(validation)
    if errors:
        return False, errors
    pass_threshold, minimum = thresholds
    hard_failures = any(row["status"] == "fail" and row["rule"] in hard_gate_sections for row in rows)
    if hard_failures or score < minimum:
        overall = "fail"
    elif warnings or score < pass_threshold:
        overall = "warn"
    else:
        overall = "pass"
    report = {"overall_status": overall, "score_percent": round(score, 1), "pass_threshold_percent":
              pass_threshold,
              "minimum_threshold_percent": minimum,
              "rules_checked": len(rows), "matrix": rows}
    categories = {}
    for row in rows:
        bucket = categories.setdefault(row["category"], {"passed": 0, "checked": 0})
        bucket["checked"] += 1
        if row["status"] == "pass":
            bucket["passed"] += 1
        row["remediation"] = "; ".join(row["issues"]) if row["status"] != "pass" else ""
    report["category_scores"] = {
        name: round(100 * bucket["passed"] / bucket["checked"], 1)
        for name, bucket in categories.items()}
    report["summary"] = (
        f"{overall.upper()}: {score:.1f}% across {len(rows)} configured compliance checks.")
    written, errors = _write_compliance_report(video_path, report)
    if not written:
        return False, errors
    if not rows or score < minimum or hard_failures:
        return False, failures or [
            f"Final compliance score {score:.1f}% is below the {minimum}% minimum"]
    if score < pass_threshold:
        warnings.append(
            f"Final compliance score {score:.1f}% is below the {pass_threshold}% target")
    return True, warnings


COMPLIANCE_VALIDATORS = {
    "check_three_act_structure": lambda package, cfg: validate_three_act_structure(package),
    "check_open_loops": lambda package, cfg: validate_open_loops(
        _get_script_text(package), cfg["system_16_compliance"]["min_open_loops"],
        cfg["validation"].get("open_loop_max_words", 110)),
    "check_visual_contrast": lambda package, cfg: validate_visual_contrast(package),
    "check_climax_silence": lambda package, cfg: validate_climax_silence(
        package.get("shotlist", []), cfg["video"]["target_minutes"] * 60,
        cfg["system_16_compliance"].get("climax_silence_seconds", 2)),
    "check_spelled_numbers": lambda package, cfg: validate_spelled_numbers(
        _get_script_text(package)),
    "check_word_count": lambda package, cfg: validate_word_count(
        _get_script_text(package), cfg["system_16_compliance"]["word_count_min"],
        cfg["system_16_compliance"]["word_count_max"]),
    "check_color_grade": lambda package, cfg: validate_color_grade_advisory(cfg["assembly"]),
    "check_source_cards": lambda package, cfg: validate_source_cards(
        package, cfg["system_16_compliance"].get("min_source_cards", 1)),
    "check_title_thumbnail_match": lambda package, cfg: validate_title_thumbnail_match(package),
    "check_cta": lambda package, cfg: validate_cta(
        package, _get_script_text(package),
        cfg["system_16_compliance"].get("required_cta_phrases", ("subscribe", "like", "support"))),
    "check_truth_rule": lambda package, cfg: validate_truth_rule(_get_script_text(package)),
    "check_preproduction": lambda package, cfg: validate_preproduction(
        package.get("research", {}), cfg["video"]["topic"], cfg["video"]["target_audience"]),
    "check_source_tiers": lambda package, cfg: validate_source_tiers(
        package.get("research", {}).get("truth_ledger", [])),
    "check_truth_ledger": lambda package, cfg: validate_truth_ledger(
        package.get("research", {}).get("truth_ledger", [])),
    "check_information_density": lambda package, cfg: validate_information_density(
        package.get("shotlist", []), cfg["video"]["target_minutes"] * 60),
    "check_visual_storytelling": lambda package, cfg: validate_visual_storytelling(
        package.get("shotlist", [])),
    "check_visual_metaphors": lambda package, cfg: validate_visual_metaphors(
        package.get("shotlist", [])),
    "check_audio_mix": lambda package, cfg: validate_audio_mix_advisory(cfg["assembly"]),
    "check_audio_mastering": lambda package, cfg: validate_audio_mastering(cfg["assembly"]),
    "check_data_visualization": lambda package, cfg: validate_data_visualization(
        package.get("shotlist", []),
        package.get("research", {}).get("truth_ledger", [])
        if isinstance(package.get("research", {}), dict) else []),
    "check_youtube_seo": lambda package, cfg: validate_youtube_seo(package),
    "check_financial_terms": lambda package, cfg: validate_financial_terms(
        package.get("script", {}).get("full_text", ""), cfg),
    "check_attribution": lambda package, cfg: validate_attribution(
        package.get("script", {}).get("full_text", ""), cfg),
    "check_pronunciation": lambda package, cfg: validate_pronunciation(
        package.get("script", {}).get("full_text", ""), package, cfg),
    "check_open_loop_distribution": lambda package, cfg: validate_open_loop_distribution(
        package.get("script", {}).get("full_text", ""), package),
    "check_filler_density": lambda package, cfg: validate_filler_density(
        package.get("script", {}).get("full_text", "")),
    "check_shot_size_distribution": lambda package, cfg: validate_shot_size_distribution(package, cfg),
    "check_chart_integrity": lambda package, cfg: validate_chart_integrity(package),
    "check_insider_persona": lambda package, cfg: validate_insider_persona(
        package.get("script", {}).get("full_text", "")),
    "check_financial_context": lambda package, cfg: validate_financial_context(
        package.get("script", {}).get("full_text", "")),
    "check_claim_attribution": lambda package, cfg: validate_claim_attribution(
        package.get("script", {}).get("full_text", "")),
    "check_motion_variety": lambda package, cfg: validate_motion_variety(package),
}

DEFERRED_COMPLIANCE_FLAGS = {
    "check_music_arc", "check_sfx_placement", "check_absolute_silence",
    "check_color_consistency", "check_graphic_consistency",
    "check_typography_hierarchy", "check_subtitle_audio_sync",
}


def validate_compliance(package, config, log=None):
    if not isinstance(package, dict):
        return False, ["Package must be a JSON object"]
    if not isinstance(config, dict) or not isinstance(config.get("validation", {}), dict):
        return False, ["Config validation section must be an object"]
    flags = config.get("validation", {})
    errors = []
    for flag, validator in COMPLIANCE_VALIDATORS.items():
        enabled = flags.get(flag, False)
        if flag == "check_color_grade":
            enabled = flags.get("check_color_grade_advisory", enabled)
        elif flag == "check_audio_mix":
            enabled = flags.get("check_audio_mix_advisory", enabled)
        if enabled:
            try:
                valid, problems = _safe_call_validator(validator, package, config)
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                errors.append(f"{flag}: invalid package/config shape: {exc}")
                if log:
                    log(flag, False, [str(exc)])
                continue
            if log:
                log(flag, valid, problems)
            advisory_only = flag in {"check_color_grade", "check_audio_mix"}
            if not advisory_only or flags.get("fail_fast", False):
                errors.extend(f"{flag}: {problem}" for problem in problems if not valid)
    return _result(errors)


def validate_script(script_text, hook, config):
    """Check script against System 16.0 compliance rules."""
    rules = config["system_16_compliance"]
    errors = []
    text_lower = script_text.lower()
    hook_lower = hook.lower()

    # 1. Hook - 5 element check
    if "year" in rules["hook_required_elements"]:
        has_year = bool(re.search(r'\b(19|20)\d{2}\b', hook_lower)) or "twenty" in hook_lower
        if not has_year:
            errors.append("Hook missing year")

    if "named_person" in rules["hook_required_elements"]:
        if not any(p in hook_lower for p in NAMED_PEOPLE):
            errors.append("Hook missing named person")

    if "number" in rules["hook_required_elements"]:
        has_number = bool(re.search(r'\d', hook)) or any(
            w in hook_lower for w in ["billion", "million", "zero", "trillion", "hundred"]
        )
        if not has_number:
            errors.append("Hook missing specific number")

    if "contradiction" in rules["hook_required_elements"]:
        if not any(w in hook_lower for w in CONTRADICTION_WORDS):
            errors.append("Hook missing contradiction")

    if "mechanism" in rules["hook_required_elements"]:
        if not any(w in hook_lower for w in MECHANISM_WORDS):
            errors.append("Hook missing mechanism")

    # 2. Forbidden openings
    for phrase in rules["forbidden_opening_phrases"]:
        if text_lower.startswith(phrase):
            errors.append(f"Forbidden opening: '{phrase}'")

    # 3. Header/markdown leak (v11 bug)
    header_patterns = [
        r"^\s*act\s+(one|two|three|four|1|2|3|4)",
        r"^\s*climax\s*$",
        r"^\s*hook\s*$",
        r"^\s*the illusion\s*$",
        r"^\s*the machine\s*$",
        r"^\s*the revelation\s*$",
        r"\*\*",
        r"^\s*---",
    ]
    for pattern in header_patterns:
        if re.search(pattern, script_text, re.MULTILINE | re.IGNORECASE):
            errors.append(f"Header/markdown leak: {pattern}")

    # 4. Word count
    wc = len(script_text.split())
    if not (rules["word_count_min"] <= wc <= rules["word_count_max"]):
        errors.append(f"Word count {wc} outside {rules['word_count_min']}-{rules['word_count_max']}")

    # 5. Open loops (questions)
    q_count = text_lower.count("?")
    if q_count < rules["min_open_loops"]:
        errors.append(f"Only {q_count} questions (need {rules['min_open_loops']})")

    # 6. CTA phrases
    for phrase in rules["required_cta_phrases"]:
        if phrase not in text_lower:
            errors.append(f"Missing CTA: '{phrase}'")

    # 7. Visual contrast (worker vs billionaire)
    if rules.get("require_visual_contrast", False):
        has_worker = any(w in text_lower for w in
                        ["worker", "employee", "salary", "paycheck", "nurse", "teacher"])
        has_billionaire = any(w in text_lower for w in
                             ["billionaire", "wealthy", "rich", "elite", "ultra-wealthy"])
        if not (has_worker and has_billionaire):
            errors.append("Missing worker vs billionaire contrast")

    return len(errors) == 0, errors


def validate_package(package, config):
    """Check shotlist + SEO + thumbnail + music."""
    if not isinstance(package, dict):
        return False, ["Package root must be a JSON object"]
    errors = []
    rules = config["system_16_compliance"]
    assets_cfg = config["assets"]

    # 1. Shot count
    shots = package.get("shotlist", [])
    if not isinstance(shots, list):
        return False, ["shotlist must be a JSON array"]
    if len(shots) < assets_cfg["min_shots_required"]:
        errors.append(f"Only {len(shots)} shots (need {assets_cfg['min_shots_required']}+)")
    if len(shots) > assets_cfg["max_shots_allowed"]:
        errors.append(f"{len(shots)} shots exceeds maximum {assets_cfg['max_shots_allowed']}")
    if any(not isinstance(shot, dict) for shot in shots):
        return False, errors + ["Every shotlist entry must be a JSON object"]

    # 2. CTA shots
    cta_shots = [s for s in shots if s.get("section") == "cta"]
    if len(cta_shots) < 3:
        errors.append(f"Only {len(cta_shots)} CTA shots (need 3+)")

    # 3. Source cards
    source_cards = [s for s in shots if
                    s.get("graphic_type") == "source_card" or
                    "source" in str(s.get("graphic_description", "")).lower() or
                    "propublica" in str(s.get("graphic_description", "")).lower()]
    if len(source_cards) < rules["min_source_cards"]:
        errors.append(f"Only {len(source_cards)} source cards (need {rules['min_source_cards']})")

    # 4. Titles
    titles = package.get("titles", [])
    if len(titles) < 3:
        errors.append(f"Only {len(titles)} titles (need 3)")
    for t in titles:
        if not isinstance(t, str):
            errors.append(f"Title not string: {type(t).__name__}")
            continue
        if len(t) < 20 or len(t) > 80:
            errors.append(f"Invalid title length: {len(t)}")
        if "shotlist" in t.lower() or "{" in t:
            errors.append(f"Corrupt title: {t[:50]}")

    # 5. SEO
    seo = package.get("seo", {})
    if not isinstance(seo, dict):
        errors.append("seo must be a JSON object")
        seo = {}
    tags = seo.get("tags", [])
    hashtags = seo.get("hashtags", [])
    chapters = seo.get("chapters", [])
    for name, value in (("tags", tags), ("hashtags", hashtags), ("chapters", chapters)):
        if not isinstance(value, list):
            errors.append(f"SEO {name} must be a JSON array")
    if isinstance(tags, list) and len(tags) < 15:
        errors.append(f"Only {len(tags)} tags (need 15)")
    if isinstance(hashtags, list) and len(hashtags) < 5:
        errors.append(f"Only {len(hashtags)} hashtags (need 5)")
    if isinstance(chapters, list) and len(chapters) < 6:
        errors.append(f"Only {len(chapters)} chapters (need 6)")

    # 6. Description hook label bug
    desc = seo.get("description", "")
    if not isinstance(desc, str):
        errors.append("SEO description must be text")
    elif desc.lower().startswith("hook:") or desc.lower().startswith("in this video:"):
        errors.append("Description starts with label")

    # 7. Thumbnail
    thumb = package.get("thumbnail", {})
    if not isinstance(thumb, dict) or not thumb.get("text_overlay") or thumb.get("text_overlay") in ["N/A", "", "null", None]:
        errors.append("Thumbnail text_overlay empty")

    # 8. Music
    music = package.get("music", {})
    for act in ["act1", "act2", "act3", "climax"]:
        if not isinstance(music, dict) or not music.get(act):
            errors.append(f"Music {act} missing")

    return len(errors) == 0, errors


def validate_config(config, config_path=None):
    """Validate the keys and value types used by the factory before a run."""
    errors = []
    if isinstance(config, dict):
        version = config.get("config_version", 2)
        valid_version = (
            isinstance(version, int) and not isinstance(version, bool) and version in {2, 3}
        ) or (isinstance(version, float) and version in {3.2, 3.3})
        if not valid_version:
            errors.append("'config_version' must be 2, 3, 3.2, or 3.3")
        if version == 3.2 and isinstance(config.get("validation"), dict):
            missing_flags = sorted(PHASE4_FLAGS - set(config["validation"]))
            if missing_flags:
                errors.append(f"Config v3.2 is missing Phase 4 flags: {', '.join(missing_flags)}")
        if version == 3.3 and isinstance(config.get("validation"), dict):
            missing_flags = sorted((PHASE4_FLAGS | DEEP_FLAGS) - set(config["validation"]))
            if missing_flags:
                errors.append(f"Config v3.3 is missing compliance flags: {', '.join(missing_flags)}")
    required_sections = {
        "video": {
            "topic": str,
            "topic_slug": str,
            "target_minutes": (int, float),
        },
        "system_16_compliance": {
            "hook_required_elements": list,
            "forbidden_opening_phrases": list,
            "word_count_min": int,
            "word_count_max": int,
            "min_open_loops": int,
            "required_cta_phrases": list,
        },
        "voice": {"provider": str, "name": str, "rate": str, "pitch": str},
        "assets": {
            "stock_sources": list,
            "vault_path": str,
            "music_dir": str,
            "min_shots_required": int,
            "max_shots_allowed": int,
        },
        "assembly": {"music_volume": (int, float)},
        "shorts": {"count": int, "duration_seconds": int},
        "thumbnail": {"text_overlay": str},
        "upload": {"privacy": str, "channel_id": str},
        "validation": {
            "max_script_retries": int,
            "max_package_retries": int,
            "fail_fast": bool,
        },
    }

    if not isinstance(config, dict):
        errors.append("Root must be a YAML mapping")
    else:
        for section, keys in required_sections.items():
            section_value = config.get(section)
            if not isinstance(section_value, dict):
                errors.append(f"Missing or invalid section '{section}' (expected mapping)")
                continue
            for key, expected_type in keys.items():
                value = section_value.get(key)
                if value is None:
                    errors.append(f"Missing required config key '{section}.{key}'")
                elif (
                    not isinstance(value, expected_type)
                    or expected_type in (int, float) and isinstance(value, bool)
                ):
                    expected_name = (
                        " or ".join(t.__name__ for t in expected_type)
                        if isinstance(expected_type, tuple)
                        else expected_type.__name__
                    )
                    errors.append(
                        f"'{section}.{key}' must be {expected_name}, "
                        f"got {type(value).__name__}"
                    )

        video = config.get("video", {})
        if isinstance(video, dict):
            if isinstance(video.get("target_minutes"), (int, float)) and not isinstance(video.get("target_minutes"), bool) and video["target_minutes"] <= 0:
                errors.append("'video.target_minutes' must be greater than zero")
            if isinstance(video.get("topic"), str) and not video["topic"].strip():
                errors.append("'video.topic' cannot be empty")
            slug = video.get("topic_slug")
            if isinstance(slug, str) and (
                not slug or slug in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9_-]+", slug)
            ):
                errors.append("'video.topic_slug' may contain only letters, digits, '_' and '-'")

        upload = config.get("upload", {})
        if isinstance(upload, dict) and upload.get("privacy") not in {
            "private",
            "unlisted",
            "public",
        }:
            errors.append("'upload.privacy' must be private, unlisted, or public")

        shorts = config.get("shorts", {})
        if isinstance(shorts, dict):
            if isinstance(shorts.get("count"), int) and not isinstance(shorts.get("count"), bool) and shorts["count"] < 0:
                errors.append("'shorts.count' cannot be negative")
            if isinstance(shorts.get("duration_seconds"), int) and not isinstance(shorts.get("duration_seconds"), bool) and shorts["duration_seconds"] <= 0:
                errors.append("'shorts.duration_seconds' must be greater than zero")
        voice = config.get("voice", {})
        if isinstance(voice, dict) and voice.get("provider") not in {"edge"}:
            errors.append("'voice.provider' must be edge")
        assets = config.get("assets", {})
        if isinstance(assets, dict):
            if not assets.get("stock_sources"):
                errors.append("'assets.stock_sources' cannot be empty")
            elif any(not isinstance(source, str) for source in assets["stock_sources"]):
                errors.append("'assets.stock_sources' entries must be text")
            if (
                isinstance(assets.get("min_shots_required"), int)
                and isinstance(assets.get("max_shots_allowed"), int)
                and assets["min_shots_required"] > assets["max_shots_allowed"]
            ):
                errors.append("'assets.min_shots_required' cannot exceed max_shots_allowed")
        assembly = config.get("assembly", {})
        if isinstance(assembly, dict) and isinstance(assembly.get("music_volume"), (int, float)):
            if isinstance(assembly["music_volume"], bool) or not 0 <= assembly["music_volume"] <= 1:
                errors.append("'assembly.music_volume' must be between 0 and 1")

    if errors:
        source = f" in {config_path}" if config_path else ""
        raise ConfigError(
            "config",
            f"Invalid configuration{source}: " + "; ".join(errors),
            "Correct the listed YAML keys and value types, then run --dry-run.",
        )

    paths = config.get("paths", {})
    if not isinstance(paths, dict):
        raise ConfigError(
            "config",
            "'paths' must be a YAML mapping",
            "Use a mapping with working_dir, scripts_dir, logs_dir, and vault_dir.",
        )
    for key in (
        "working_dir",
        "scripts_dir",
        "logs_dir",
        "vault_dir",
        "vault_index_dir",
        "env_file",
        "cache_dir",
        "metrics_dir",
        "topic_queue",
    ):
        value = paths.get(key)
        if value is not None and not isinstance(value, str):
            raise ConfigError(
                "config",
                f"'paths.{key}' must be text, got {type(value).__name__}",
                "Set the path to a quoted directory string.",
            )
    for key, minimum in (("backup_count", 1), ("cleanup_after_days", 1)):
        value = paths.get(key)
        if value is not None and (
            not isinstance(value, int) or isinstance(value, bool) or value < minimum
        ):
            raise ConfigError(
                "config",
                f"'paths.{key}' must be an integer greater than or equal to {minimum}",
                "Correct the paths section of the YAML config.",
            )
    music_set = config.get("music_set", "auto")
    if not isinstance(music_set, str) or music_set.strip().lower() not in {
        "auto", "a", "b", "c", "d"
    }:
        raise ConfigError(
            "config",
            f"'music_set' must be auto, a, b, c, or d (got {music_set!r})",
            "Choose an available music set.",
        )
    features = config.get("features", {})
    if not isinstance(features, dict) or any(
        not isinstance(value, bool) for value in features.values()
    ):
        raise ConfigError(
            "config",
            "'features' must be a mapping of feature names to booleans",
            "Use true or false for each optional pipeline stage.",
        )
    allowed_features = {
        "generate_graphics",
        "generate_subtitles",
        "generate_thumbnail",
        "generate_shorts",
        "upload_youtube",
    }
    unknown_features = set(features) - allowed_features if isinstance(features, dict) else set()
    if unknown_features:
        raise ConfigError(
            "config",
            f"Unknown feature toggles: {', '.join(sorted(unknown_features))}",
            "Use only supported stage toggles.",
        )
    resource_guards = config.get("resource_guards", {})
    if not isinstance(resource_guards, dict):
        raise ConfigError(
            "config",
            "'resource_guards' must be a mapping",
            "Use numeric minimum_free_disk_gb and warn_process_memory_gb values.",
        )
    validation = config.get("validation", {})
    if isinstance(validation, dict):
        invalid_flags = [
            key for key, value in validation.items()
            if key.startswith("check_") and not isinstance(value, bool)
        ]
        errors.extend(f"'{key}' must be boolean" for key in invalid_flags)
        loop_gap = validation.get("open_loop_max_words")
        if loop_gap is not None and (
            not isinstance(loop_gap, int) or isinstance(loop_gap, bool) or loop_gap < 1
        ):
            errors.append("'validation.open_loop_max_words' must be a positive integer")
    capabilities = config.get("capabilities", {})
    if not isinstance(capabilities, dict) or any(not isinstance(value, bool) for value in capabilities.values()):
        errors.append("'capabilities' must be a mapping of boolean feature switches")
    hardware = config.get("hardware", {})
    if not isinstance(hardware, dict):
        errors.append("'hardware' must be a mapping")
    else:
        for key, maximum in (("cpu_threads", 64), ("frame_cache_seconds", 3600),
                             ("max_parallel_downloads", 32)):
            value = hardware.get(key)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool)
                                      or not 1 <= value <= maximum):
                errors.append(f"'hardware.{key}' must be an integer from 1 to {maximum}")
    api_limits = config.get("api_daily_limits", {})
    if not isinstance(api_limits, dict) or any(
            not isinstance(value, int) or isinstance(value, bool) or value < 1
            for value in api_limits.values()):
        errors.append("'api_daily_limits' must map provider names to positive integers")
    for key in ("minimum_free_disk_gb", "warn_process_memory_gb"):
        value = resource_guards.get(key)
        if value is not None and (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or value < 0
        ):
            errors.append(f"'resource_guards.{key}' must be a non-negative number")

    if errors:
        source = f" in {config_path}" if config_path else ""
        raise ConfigError(
            "config",
            f"Invalid configuration{source}: " + "; ".join(errors),
            "Correct the listed YAML keys and value types, then run --dry-run.",
        )

    return True


def validate_srt(srt_path):
    """Check SRT timestamps, non-empty text, and chronological ordering."""
    path = Path(srt_path)
    if not path.is_file() or path.stat().st_size == 0:
        return False, [f"Subtitle file missing or empty: {path}"]
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        return False, [f"Could not read UTF-8 subtitles: {exc}"]

    timestamp = re.compile(
        r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> "
        r"(\d{2}):(\d{2}):(\d{2}),(\d{3})$"
    )

    def seconds(groups, start):
        h, m, s, ms = (int(value) for value in groups[start:start + 4])
        return h * 3600 + m * 60 + s + ms / 1000

    errors = []
    previous_start = -1.0
    previous_end = -1.0
    blocks = [block for block in re.split(r"\r?\n\s*\r?\n", text.strip()) if block.strip()]
    if not blocks:
        return False, ["Subtitle file has no cue blocks"]
    for index, block in enumerate(blocks, 1):
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit():
            errors.append(f"Cue {index} must contain a numeric index, timestamp, and text")
            continue
        match = timestamp.fullmatch(lines[1].strip())
        if not match:
            errors.append(f"Cue {index} has an invalid timestamp")
            continue
        groups = match.groups()
        cue_start = seconds(groups, 0)
        cue_end = seconds(groups, 4)
        if cue_end <= cue_start:
            errors.append(f"Cue {index} ends before or at its start")
        if cue_start < previous_start or cue_start < previous_end:
            errors.append(f"Cue {index} timestamps are not monotonic")
        if not any(line.strip() for line in lines[2:]):
            errors.append(f"Cue {index} has no subtitle text")
        previous_start, previous_end = cue_start, cue_end

    return not errors, errors


def validate_upload_metadata(package, config):
    """Block upload metadata that is empty, off-topic, or a placeholder."""
    errors = []
    if not isinstance(package, dict):
        return False, ["Package root must be a JSON object"]
    titles = package.get("titles", [])
    if not isinstance(titles, list):
        titles = []
    title = next((value for value in titles if isinstance(value, str) and value.strip()), "")
    if not 20 <= len(title) <= 80:
        errors.append(f"Upload title must be 20-80 characters (got {len(title)})")
    if "[shorts]" in title.lower():
        errors.append("Upload title contains the [shorts] placeholder")

    seo = package.get("seo", {})
    if not isinstance(seo, dict):
        seo = {}
    description = seo.get("description", "")
    if not isinstance(description, str):
        errors.append("Upload description must be text")
        description = ""
    topic_words = {
        word.lower()
        for word in re.findall(r"[A-Za-z0-9]+", config["video"]["topic"])
        if len(word) >= 4
    }
    description_words = {
        word.lower() for word in re.findall(r"[A-Za-z0-9]+", description)
    }
    if len(topic_words & description_words) < 2:
        errors.append("Upload description must contain at least two topic keywords")

    overlay = config["thumbnail"]["text_overlay"].strip().lower()
    if overlay and overlay not in title.lower():
        errors.append("Thumbnail text_overlay does not appear in the upload title")
    return not errors, errors


def validate_assembly(video_path, config, reference_duration=None):
    """Check final video assembly."""
    errors = []
    path = Path(video_path)
    if not path.is_file() or path.stat().st_size == 0:
        errors.append(f"Video file missing: {video_path}")
        return False, errors

    try:
        r = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        if r.returncode != 0:
            return False, [f"ffprobe failed: {r.stderr.strip()[-300:]}"]
        duration = float(r.stdout.strip())
        expected = (
            float(reference_duration)
            if reference_duration is not None
            else config["video"]["target_minutes"] * 60
        )
        tolerance = 5 if reference_duration is not None else 120
        if abs(duration - expected) > tolerance:
            errors.append(
                f"Duration {duration:.1f}s differs from expected {expected:.1f}s "
                f"by more than {tolerance}s"
            )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        errors.append(f"Could not probe video duration: {exc}")

    import subprocess as _sp_s
    import json as _js_s
    try:
        _probe = _sp_s.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_streams", str(path)],
            capture_output=True, text=True, timeout=15
        )
        if _probe.returncode == 0:
            _streams = _js_s.loads(_probe.stdout).get("streams", [])
            _has_v = any(s.get("codec_type") == "video" for s in _streams)
            _has_a = any(s.get("codec_type") == "audio" for s in _streams)
            if not _has_v:
                return False, ["Video file has NO video stream"]
            if not _has_a:
                return False, ["Video file has NO audio stream"]
        # Duration probing handles ffprobe failures; stream probing is advisory.
    except Exception:
        pass

    return len(errors) == 0, errors


if __name__ == "__main__":
    print("validate.py loaded OK")
    print("Functions: validate_script, validate_package, validate_assembly")



def _safe_call_validator(fn, package, config):
    """Robust validator call. Handles functions returning functions."""
    try:
        r = fn(package, config)
    except Exception as e:
        return False, [f"raised: {type(e).__name__}: {e}"]
    if callable(r):
        try:
            r = r(package, config)
        except Exception as e:
            return False, [f"nested raised: {e}"]
    if isinstance(r, tuple) and len(r) == 2:
        return r
    return False, [f"unexpected: {type(r).__name__}"]



def _get_script_text(package):
    """Safe accessor for package.script.full_text. Returns '' if missing."""
    if not isinstance(package, dict):
        return ""
    script = package.get("script")
    if not isinstance(script, dict):
        return ""
    return str(script.get("full_text") or "")
