"""Shared shot-count calculations and deterministic short-shotlist expansion."""

import math
import re


def shot_count_range(target_minutes, shots_per_minute_min, shots_per_minute_max):
    """Compute inclusive integer shot-count bounds for a target duration."""
    values = (target_minutes, shots_per_minute_min, shots_per_minute_max)
    if any(not isinstance(value, (int, float)) or isinstance(value, bool)
           or not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError("Target minutes and shots-per-minute rates must be positive numbers")
    if shots_per_minute_min > shots_per_minute_max:
        raise ValueError("Minimum shots-per-minute rate cannot exceed the maximum rate")
    minimum = math.ceil(target_minutes * shots_per_minute_min)
    maximum = math.floor(target_minutes * shots_per_minute_max)
    if minimum > maximum:
        raise ValueError("Target duration is too short for the configured shot-count range")
    return minimum, maximum


def _paragraph_beats(script):
    paragraphs = [paragraph.strip() for paragraph in re.split(r"\n\s*\n", script) if paragraph.strip()]
    beats = []
    for paragraph in paragraphs:
        sentences = [sentence.strip() for sentence in
                     re.split(r"(?<=[.!?])\s+", paragraph) if sentence.strip()]
        for sentence in sentences or [paragraph]:
            words = sentence.split()
            if len(words) > 15:
                midpoint = len(words) // 2
                beats.extend((" ".join(words[:midpoint]), " ".join(words[midpoint:])))
            else:
                beats.append(sentence)
    return [beat.strip() for beat in beats if beat.strip()]


def auto_expand_shotlist(package, target_min_shots, shot_duration=8):
    """Add script-derived visual beats when a valid package has too few shots."""
    if not isinstance(package, dict):
        raise ValueError("Package must be an object")
    shots = package.get("shotlist", [])
    if not isinstance(shots, list) or any(not isinstance(shot, dict) for shot in shots):
        raise ValueError("Package shotlist must be a list of objects")
    if not isinstance(target_min_shots, int) or isinstance(target_min_shots, bool) or target_min_shots < 0:
        raise ValueError("Target minimum shots must be a non-negative integer")
    if (not isinstance(shot_duration, (int, float)) or isinstance(shot_duration, bool)
            or not math.isfinite(shot_duration) or shot_duration <= 0):
        raise ValueError("Expanded shot duration must be a positive number")
    if len(shots) >= target_min_shots:
        return package, 0

    script_data = package.get("script", {})
    script = script_data.get("full_text", "") if isinstance(script_data, dict) else ""
    if not isinstance(script, str) or not script.strip():
        raise ValueError("Cannot expand shotlist without script.full_text")
    beats = _paragraph_beats(script)
    if not beats:
        raise ValueError("Cannot expand shotlist because the script has no usable paragraphs")

    needed = target_min_shots - len(shots)
    existing_ids = {str(shot.get("shot_id", "")) for shot in shots}
    additions = []
    for index in range(needed):
        beat = beats[index % len(beats)]
        shot_number = len(shots) + index + 1
        shot_id = f"auto_{shot_number:02d}"
        while shot_id in existing_ids:
            shot_number += 1
            shot_id = f"auto_{shot_number:02d}"
        existing_ids.add(shot_id)
        query = " ".join(beat.split()[:10])
        additions.append({
            "shot_id": shot_id,
            "timestamp": "",
            "duration": shot_duration,
            "section": "act2",
            "source": "pixabay",
            "search_query_pixabay": query,
            "search_query_coverr": query,
            "search_query_pexels": query,
            "search_query_mixkit": query,
            "ai_prompt": None,
            "negative_prompt": None,
            "description": f"Visual representation of: {beat[:200]}",
            "graphic_type": None,
            "shot_size": "medium",
            "information_beat": beat,
            "visual_metaphor": f"Visual interpretation of: {beat[:120]}",
            "camera_movement": "slow push in",
            "lens": "35mm",
            "lighting": "natural cinematic light",
            "backup_asset": None,
        })

    insert_at = next(
        (index for index, shot in enumerate(shots)
         if shot.get("section") in {"act3", "climax", "cta"}),
        len(shots),
    )
    package["shotlist"] = shots[:insert_at] + additions + shots[insert_at:]
    return package, len(additions)
