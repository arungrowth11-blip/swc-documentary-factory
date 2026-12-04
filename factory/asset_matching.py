"""Shot-to-media matching helpers shared by the repair stage and tests."""


def _media_matches_shot(path, shot_id):
    stem = path.stem.casefold()
    normalized = str(shot_id).casefold()
    return (
        stem == normalized
        or stem.startswith(f"{normalized}_")
        or stem.startswith(f"{normalized}-")
    )


def _is_graphic_shot(shot):
    if shot.get("source") == "graphic":
        return True
    graphic_type = str(shot.get("graphic_type", "")).strip().casefold()
    return graphic_type not in {"", "none", "text"}


def missing_media_shot_ids(shot_lookup, available_files):
    """Return only stock shots without matching media; rendered graphics are separate."""
    return [
        shot_id
        for shot_id, shot in shot_lookup.items()
        if not _is_graphic_shot(shot)
        and not any(_media_matches_shot(path, shot_id) for path in available_files)
    ]
