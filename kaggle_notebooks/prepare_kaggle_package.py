"""Build a secret-free, portable input archive for a Kaggle render run."""

import argparse
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath

import yaml


_EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    "cache",
    "logs",
    "metrics",
    "node_modules",
    "venv",
    "venv312",
}


def _is_sensitive(name):
    lowered = name.lower()
    return (
        lowered in {".env", ".env.local", "youtube_token.pickle"}
        or lowered.startswith(".env.")
        or any(
            marker in lowered
            for marker in ("client_secret", "credential", "oauth", "token")
        )
        or lowered.endswith((".pickle", ".pkl", ".key"))
        or ".partial" in lowered
        or lowered.endswith((".bak", ".log"))
    )


def _without_credentials(value):
    sensitive_keys = (
        "api_key",
        "client_secret",
        "refresh_token",
        "access_token",
        "password",
        "credentials",
    )
    if isinstance(value, dict):
        return {
            key: _without_credentials(item)
            for key, item in value.items()
            if not any(marker in str(key).lower() for marker in sensitive_keys)
        }
    if isinstance(value, list):
        return [_without_credentials(item) for item in value]
    return value


def _copy_tree(source, destination, suffixes=None):
    source = Path(source)
    if not source.is_dir():
        return
    for current, directories, filenames in os.walk(source):
        directories[:] = sorted(
            name for name in directories
            if name not in _EXCLUDED_DIRS and not name.startswith("venv")
        )
        current_path = Path(current)
        relative = current_path.relative_to(source)
        target_dir = Path(destination) / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for filename in filenames:
            if _is_sensitive(filename):
                continue
            source_file = current_path / filename
            if source_file.is_symlink():
                continue
            if suffixes is not None and source_file.suffix.lower() not in suffixes:
                continue
            shutil.copy2(source_file, target_dir / filename)


def _resolve_mapping_source(raw_path, repo_root, package_dir):
    raw_text = str(raw_path).strip()
    mapped = Path(raw_text).expanduser()
    windows_path = PureWindowsPath(raw_text)
    name = windows_path.name if windows_path.name else mapped.name

    if mapped.is_absolute():
        candidates = [
            mapped,
            package_dir / "graphics_output" / name,
            repo_root / "vault" / "pixabay" / name,
            repo_root / "vault" / name,
        ]
    else:
        candidates = [
            package_dir / mapped,
            repo_root / "vault" / mapped,
            repo_root / "vault" / "pixabay" / mapped,
            package_dir / "graphics_output" / name,
        ]
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def _portable_clips(source_package, payload_package, repo_root):
    mapping_file = source_package / "clips_mapping.json"
    if not mapping_file.is_file():
        raise FileNotFoundError(f"Package is missing {mapping_file.name}")
    try:
        mapping = json.loads(mapping_file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read {mapping_file}: {exc}") from exc
    if not isinstance(mapping, dict):
        raise ValueError("clips_mapping.json must contain a JSON object")

    media_dir = payload_package / "_cloud_media"
    copied_sources = {}
    for shot_id, raw_path in mapping.items():
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(f"Clip mapping for {shot_id!r} is empty or invalid")
        source = _resolve_mapping_source(raw_path, repo_root, source_package)
        if source is None:
            raise FileNotFoundError(
                f"Mapped media for {shot_id!r} is unavailable: {raw_path}"
            )
        try:
            relative = source.resolve().relative_to(source_package.resolve())
        except ValueError:
            source_key = str(source.resolve())
            relative = copied_sources.get(source_key)
            if relative is None:
                media_dir.mkdir(parents=True, exist_ok=True)
                safe_shot = re.sub(r"[^A-Za-z0-9_-]+", "_", str(shot_id)).strip("_")
                target = media_dir / f"{safe_shot or 'clip'}{source.suffix.lower()}"
                if target.exists():
                    target = media_dir / (
                        f"{safe_shot or 'clip'}_{len(list(media_dir.iterdir()))}"
                        f"{source.suffix.lower()}"
                    )
                shutil.copy2(source, target)
                relative = target.relative_to(payload_package)
                copied_sources[source_key] = relative
        mapping[shot_id] = relative.as_posix()

    (payload_package / "clips_mapping.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def locate_package(working_dir, topic_slug):
    working_dir = Path(working_dir)
    matches = [
        path.parent
        for path in working_dir.glob(f"*{topic_slug}/documentary_package.json")
        if path.parent.name == topic_slug or path.parent.name.endswith(f"_{topic_slug}")
    ]
    return sorted(matches, key=lambda path: path.name)[-1] if matches else None


def restore_music_assets(source_root, music_root):
    source_root = Path(source_root).resolve()
    music_root = Path(music_root).resolve()
    music_root.mkdir(parents=True, exist_ok=True)
    found = set()
    for candidate in source_root.rglob("set_*"):
        if candidate.is_dir() and re.fullmatch(r"set_[a-d]", candidate.name):
            tracks = [
                candidate / f"music_act{index}.mp3" for index in (1, 2, 3)
            ]
            if all(track.is_file() and track.stat().st_size > 0 for track in tracks):
                found.add(candidate)
    if not found:
        raise FileNotFoundError(
            "Kaggle asset dataset must contain at least one set_a-set_d directory "
            "with music_act1.mp3, music_act2.mp3, and music_act3.mp3."
        )
    for source in sorted(found):
        destination = music_root / source.name
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(source, destination)
    return sorted(found)


def _copy_music_sets(source_root, destination_root, preference):
    source_root = Path(source_root)
    destination_root = Path(destination_root)
    if preference not in {"auto", "a", "b", "c", "d"}:
        raise ValueError(f"Invalid music-set preference: {preference!r}")
    complete_sets = [
        source_root / f"set_{letter}"
        for letter in "abcd"
        if all(
            (track := source_root / f"set_{letter}" / f"music_act{index}.mp3").is_file()
            and track.stat().st_size > 0
            for index in (1, 2, 3)
        )
    ]
    if preference in {"a", "b", "c", "d"}:
        selected = source_root / f"set_{preference}"
        if selected not in complete_sets:
            raise FileNotFoundError(
                f"Configured music set {preference!r} is missing one or more act tracks"
            )
    elif preference == "auto" and not complete_sets:
        raise FileNotFoundError(
            "No complete music set is available; each set requires music_act1.mp3 "
            "through music_act3.mp3."
        )
    for source in complete_sets:
        _copy_tree(source, destination_root / source.name)


def build_payload(repo_root, package_dir, config_path, output_zip):
    repo_root = Path(repo_root).resolve()
    package_dir = Path(package_dir).resolve()
    config_path = Path(config_path).resolve()
    output_zip = Path(output_zip).resolve()
    if not package_dir.is_dir():
        raise FileNotFoundError(f"Package directory does not exist: {package_dir}")
    if not (package_dir / "documentary_package.json").is_file():
        raise FileNotFoundError(f"Package is missing documentary_package.json: {package_dir}")
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file does not exist: {config_path}")

    config = _without_credentials(
        yaml.safe_load(config_path.read_text(encoding="utf-8-sig")) or {}
    )
    if not isinstance(config, dict):
        raise ValueError("The pipeline config must contain a YAML mapping")

    with tempfile.TemporaryDirectory(prefix="swc-kaggle-") as temporary:
        workspace = Path(temporary) / "swc"
        workspace.mkdir()
        _copy_tree(repo_root / "factory", workspace / "factory", {".py"})
        _copy_tree(repo_root / "scripts", workspace / "scripts", {".py"})
        _copy_tree(repo_root / "assets", workspace / "assets")
        _copy_tree(repo_root / "visualkit", workspace / "visualkit")
        _copy_music_sets(
            repo_root / "vault" / "music",
            workspace / "vault" / "music",
            str(config.get("music_set", "auto")).strip().lower(),
        )
        _copy_tree(repo_root / "vault" / "sfx", workspace / "vault" / "sfx")
        _copy_tree(repo_root / "vault" / "fonts", workspace / "vault" / "fonts")
        requirements = repo_root / "requirements.txt"
        if requirements.is_file():
            shutil.copy2(requirements, workspace / "requirements.txt")

        payload_package = workspace / "working" / package_dir.name
        _copy_tree(package_dir, payload_package)
        for directory in (
            workspace / "vault" / "pixabay",
            workspace / "vault" / "music",
            workspace / "config",
            workspace / "factory" / "logs",
        ):
            directory.mkdir(parents=True, exist_ok=True)
        _portable_clips(package_dir, payload_package, repo_root)

        paths = config.setdefault("paths", {})
        paths.update({
            "working_dir": "working",
            "scripts_dir": "scripts",
            "logs_dir": "factory/logs",
            "vault_dir": "vault",
            "vault_index_dir": "vault_index",
            "env_file": "config/.env",
            "cache_dir": "factory/cache",
            "metrics_dir": "factory/metrics",
        })
        assets = config.setdefault("assets", {})
        assets["vault_path"] = "vault/pixabay"
        assets["music_dir"] = "vault/music"
        cloud_config = workspace / "factory" / "cloud_config.yaml"
        cloud_config.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        manifest = {
            "package_dir": f"working/{package_dir.name}",
            "config_file": "factory/cloud_config.yaml",
            "topic_slug": str(
                config.get("video", {}).get("topic_slug") or package_dir.name
            ),
        }
        (workspace / "swc-kaggle-manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n",
            encoding="utf-8",
        )

        output_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(
            output_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
        ) as archive:
            for path in sorted(workspace.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(workspace.parent))
    return output_zip


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--package-dir", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        output = build_payload(
            args.repo_root, args.package_dir, args.config, args.output
        )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.exit(1, f"Could not prepare Kaggle package: {exc}\n")
    print(f"Prepared Kaggle package archive: {output} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
