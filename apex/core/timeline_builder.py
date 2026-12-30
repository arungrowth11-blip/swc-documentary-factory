from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Optional

from apex.core.schema import ChannelConfig, LanguageTrack, MasterTimeline, MoodTag, ShotSpec
from apex.core.script_tournament import _ensure_climax_shot


def _tokens(text: str) -> list[str]:
    return [token.casefold().strip(".,!?;:'\"()[]{}—–-") for token in re.findall(r"[\w’'-]+", text, flags=re.UNICODE) if token.strip(".,!?;:'\"()[]{}—–-")]


def _match_narration_span(narration: str, word_stamps: list, search_from: int) -> Optional[tuple[int, int, float]]:
    needle = _tokens(narration)
    if not needle or search_from >= len(word_stamps):
        return None
    spoken = [_tokens(stamp.word) for stamp in word_stamps]
    spoken = [tokens[0] if tokens else "" for tokens in spoken]
    min_len = max(1, len(needle) - max(2, len(needle) // 4))
    max_len = len(needle) + max(2, len(needle) // 4)
    best: Optional[tuple[int, int, float]] = None
    target = " ".join(needle)
    for start in range(search_from, len(spoken)):
        if not spoken[start]:
            continue
        for size in range(min_len, min(max_len, len(spoken) - start) + 1):
            candidate_tokens = spoken[start:start + size]
            if any(not token for token in candidate_tokens):
                continue
            candidate = " ".join(candidate_tokens)
            score = difflib.SequenceMatcher(a=target, b=candidate, autojunk=False).ratio()
            score -= abs(size - len(needle)) * 0.003
            if best is None or score > best[2]:
                best = (start, start + size - 1, score)
        if best and best[2] >= 0.995:
            break
    return best if best and best[2] >= 0.48 else None


def _fallback_next_word(word_stamps: list, cursor: int) -> tuple[int, int]:
    if cursor >= len(word_stamps):
        raise ValueError("Not enough real word timestamps to place every shot without inventing timing.")
    return cursor, cursor


def build_audio_first_timeline(project_id: str, topic: str, config: ChannelConfig, primary_track: LanguageTrack,
                               secondary_tracks: dict[str, LanguageTrack], raw_shots: list[ShotSpec]) -> MasterTimeline:
    """Align cuts to spoken word starts and guarantee a continuous, non-overlapping sequence."""
    if not raw_shots:
        raise ValueError("raw_shots must contain at least one shot")
    if primary_track.lang_code != config.primary_lang:
        raise ValueError("primary_track.lang_code must match config.primary_lang")
    word_stamps = sorted(primary_track.words, key=lambda item: (item.start_sec, item.end_sec))
    if not word_stamps:
        raise ValueError("primary_track must contain real word timestamps")
    duration = float(primary_track.duration_sec or max(word.end_sec for word in word_stamps))
    if duration <= 0:
        raise ValueError("primary_track.duration_sec must be positive")

    spans: list[tuple[int, int]] = []
    cursor = 0
    for shot in raw_shots:
        match = _match_narration_span(shot.narration_en, word_stamps, cursor)
        first, last = (match[0], match[1]) if match else _fallback_next_word(word_stamps, cursor)
        spans.append((first, last))
        cursor = last + 1

    boundaries = [0.0]
    for index in range(1, len(raw_shots)):
        matched_start = float(word_stamps[spans[index][0]].start_sec)
        previous = boundaries[-1]
        if matched_start <= previous:
            next_index = spans[index][0]
            while next_index < len(word_stamps) and word_stamps[next_index].start_sec <= previous:
                next_index += 1
            if next_index >= len(word_stamps):
                raise ValueError(f"Cannot find a later exact word boundary for shot {raw_shots[index].shot_id}.")
            matched_start = float(word_stamps[next_index].start_sec)
            spans[index] = (next_index, max(next_index, spans[index][1]))
        if matched_start >= duration:
            raise ValueError(f"Shot {raw_shots[index].shot_id} starts at or beyond audio duration.")
        boundaries.append(round(matched_start, 6))
    boundaries.append(round(duration, 6))

    aligned: list[ShotSpec] = []
    for index, shot in enumerate(raw_shots):
        start = boundaries[index]
        end = min(boundaries[index + 1], duration)
        if end <= start:
            raise ValueError(f"Audio-first alignment produced a zero-length interval for shot {shot.shot_id}.")
        aligned.append(shot.model_copy(update={"start_sec": start, "end_sec": end}))

    aligned = _ensure_climax_shot(aligned)
    climax = next(
        (
            shot for shot in aligned
            if shot.mood == MoodTag.CLIMAX or "climax" in shot.act.lower()
        ),
        None,
    )
    silence_window = None
    if climax is not None and float(climax.start_sec) >= 0.5:
        win_end = round(float(climax.start_sec), 3)
        win_start = round(max(0.0, float(climax.start_sec) - 2.0), 3)
        if win_start < win_end <= duration:
            silence_window = {"start_sec": win_start, "end_sec": win_end}

    tracks = {config.primary_lang: primary_track}
    for lang, track in secondary_tracks.items():
        if lang != track.lang_code:
            raise ValueError(f"secondary_tracks key {lang!r} does not match track lang_code {track.lang_code!r}.")
        tracks[lang] = track
    return MasterTimeline(project_id=project_id, channel_id=config.channel_id, topic=topic,
        primary_lang=config.primary_lang, secondary_langs=list(secondary_tracks.keys()),
        visual_bible=config.visual_bible, tracks=tracks, shots=aligned,
        climax_silence_window=silence_window)


def save_master_timeline(timeline: MasterTimeline, out_path: Path) -> Path:
    """Persist a validated master timeline with an atomic UTF-8 JSON write."""
    destination = Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(timeline.model_dump_json(indent=2))
        handle.write("\n")
        handle.flush()
    temporary.replace(destination)
    return destination
