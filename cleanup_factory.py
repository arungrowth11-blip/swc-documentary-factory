"""Organize SWC helper scripts, prune old backups, and update Video 4 config."""

from datetime import datetime, timedelta
from pathlib import Path
import re
import sys
import tempfile

import yaml


ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = ROOT / "scripts"
BACKUPS_DIR = SCRIPTS_DIR / "_backups"
FIXES_DIR = ROOT / "_fixes"
CONFIG_PATH = ROOT / "factory" / "config_video4.yaml"
RETENTION = timedelta(days=30)


def move_without_overwrite(source, destination_dir):
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / source.name
    if destination.exists():
        stem, suffix = source.stem, source.suffix
        index = 1
        while True:
            candidate = destination_dir / f"{stem}_{index}{suffix}"
            if not candidate.exists():
                destination = candidate
                break
            index += 1
    source.replace(destination)
    return destination


def move_matching_files(paths, destination_dir):
    moved = 0
    errors = []
    for source in paths:
        try:
            move_without_overwrite(source, destination_dir)
            moved += 1
        except OSError as exc:
            errors.append(f"Could not move {source}: {exc}")
    return moved, errors


def delete_old_files(directories, cutoff):
    deleted = 0
    errors = []
    for directory in directories:
        if not directory.exists():
            continue
        for path in directory.rglob("*"):
            if not path.is_file():
                continue
            try:
                if datetime.fromtimestamp(path.stat().st_mtime) < cutoff:
                    path.unlink()
                    deleted += 1
            except OSError as exc:
                errors.append(f"Could not delete {path}: {exc}")
    return deleted, errors


def set_yaml_value(text, section, key, value):
    section_pattern = re.compile(
        rf"(?m)^{re.escape(section)}:[ \t]*(?:\#.*)?$"
    )
    match = section_pattern.search(text)
    if not match:
        raise ValueError(f"Missing YAML section: {section}")

    next_section = re.search(r"(?m)^[A-Za-z_][A-Za-z0-9_-]*:", text[match.end():])
    section_end = match.end() + next_section.start() if next_section else len(text)
    section_text = text[match.end():section_end]
    key_pattern = re.compile(
        rf"(?m)^([ \t]+){re.escape(key)}:[ \t]*[^\r\n]*"
    )
    key_match = key_pattern.search(section_text)
    replacement = f"{key}: {value}"

    if key_match:
        current = key_match.group(0)
        indent = key_match.group(1)
        updated = f"{indent}{replacement}"
        if current == updated:
            return text, False
        section_text = (
            section_text[:key_match.start()]
            + updated
            + section_text[key_match.end():]
        )
    else:
        newline = "\r\n" if "\r\n" in text else "\n"
        section_text += f"{newline}  {replacement}{newline}"

    return text[:match.end()] + section_text + text[section_end:], True


def update_config():
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(f"Config not found: {CONFIG_PATH}")

    original = CONFIG_PATH.read_text(encoding="utf-8")
    updated = original
    changes = []
    for section, key, value in (
        ("system_16_compliance", "word_count_min", "1100"),
        ("validation", "open_loop_max_words", "250"),
        ("subtitles", "burn_hindi", "false"),
    ):
        updated, changed = set_yaml_value(updated, section, key, value)
        if changed:
            changes.append(f"{section}.{key}")

    parsed = yaml.safe_load(updated)
    expected = (
        parsed.get("system_16_compliance", {}).get("word_count_min") == 1100
        and parsed.get("validation", {}).get("open_loop_max_words") == 250
        and parsed.get("subtitles", {}).get("burn_hindi") is False
    )
    if not expected:
        raise ValueError("Updated YAML did not parse to the requested values")

    if updated != original:
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=CONFIG_PATH.parent,
                prefix=f".{CONFIG_PATH.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary.write(updated)
                temporary_path = Path(temporary.name)
            temporary_path.replace(CONFIG_PATH)
        finally:
            if temporary_path and temporary_path.exists():
                temporary_path.unlink()
    return changes


def main():
    errors = []
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    FIXES_DIR.mkdir(parents=True, exist_ok=True)

    backup_files = sorted(
        path for path in SCRIPTS_DIR.glob("*.py.*_bak") if path.is_file()
    )
    backups_moved, move_errors = move_matching_files(backup_files, BACKUPS_DIR)
    errors.extend(move_errors)

    fix_files = sorted(
        path
        for pattern in ("fix_*.py", "recover*.py")
        for path in ROOT.glob(pattern)
        if path.is_file()
    )
    fixes_moved, move_errors = move_matching_files(fix_files, FIXES_DIR)
    errors.extend(move_errors)

    cutoff = datetime.now() - RETENTION
    old_files_deleted, delete_errors = delete_old_files(
        (BACKUPS_DIR, FIXES_DIR), cutoff
    )
    errors.extend(delete_errors)

    try:
        config_updates = update_config()
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        config_updates = []
        errors.append(f"Could not update config: {exc}")

    print(f"Backups moved: {backups_moved}")
    print(f"Fix scripts moved: {fixes_moved}")
    print(f"Old files deleted: {old_files_deleted}")
    print(f"Config keys updated: {config_updates}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
