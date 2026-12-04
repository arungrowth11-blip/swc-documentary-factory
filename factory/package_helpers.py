"""Helpers for constructing production package shot metadata."""


def build_source_card_shot(shot_id, entry):
    """Build a cited source-card shot with the required PIL graphic schema."""
    source_card = {
        "source_id": entry["source_id"],
        "claim": entry.get("claim", ""),
        "source": entry.get("source", ""),
        "date": entry.get("date", ""),
        "source_tier": entry.get("source_tier", ""),
    }
    return {
        "shot_id": shot_id,
        "timestamp": "",
        "duration": 6,
        "section": "act3",
        "source": "graphic",
        "graphic_type": "source_card",
        "graphic_description": f"Source: {source_card['source']} ({source_card['date']})",
        "source_card": source_card,
        "renderer": "pil",
        "font_sizes": {"title": 64, "subtitle": 32, "body": 20},
        "gold_frame_percent": 12,
        "shot_size": "close",
        "information_beat": source_card["claim"],
        "visual_metaphor": "documented evidence behind the claim",
        "camera_movement": "slow push in",
        "data_source": source_card["source"],
    }
