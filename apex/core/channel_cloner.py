from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

from apex.core.config_loader import load_channel_config


def clone_channel(source: str, target: str, display_name: str, niche: str, primary_lang: str = "hi",
                  aspect_ratio: str = "16:9", duration_minutes: float = 10.0,
                  repo_root: Path | None = None) -> Path:
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,48}", target):
        raise ValueError("target must be a lowercase channel ID using letters, digits, '_' or '-'.")
    if source == target:
        raise ValueError("Source and target channel IDs must differ.")
    if primary_lang not in {"en", "hi"}:
        raise ValueError("primary_lang must be 'en' or 'hi'.")
    if aspect_ratio not in {"16:9", "9:16"}:
        raise ValueError("aspect_ratio must be '16:9' or '9:16'.")
    if not display_name.strip() or not niche.strip():
        raise ValueError("display_name and niche are required.")
    if not 0.5 < float(duration_minutes) <= 30.0:
        raise ValueError("duration_minutes must be greater than 0.5 and at most 30.")
    source_dir = root / "channels" / source
    target_dir = root / "channels" / target
    source_yaml = source_dir / "channel.yaml"
    if not source_yaml.is_file():
        raise FileNotFoundError(f"Source channel config does not exist: {source_yaml}")
    if target_dir.exists():
        raise FileExistsError(f"Target channel already exists: {target_dir}")
    shutil.copytree(source_dir, target_dir)
    try:
        config: dict[str, Any] = yaml.safe_load((target_dir / "channel.yaml").read_text(encoding="utf-8"))
        config["channel_id"] = target
        config["display_name"] = display_name.strip()
        config["niche"] = niche.strip()
        config["primary_lang"] = primary_lang
        config["secondary_langs"] = ["hi" if primary_lang == "en" else "en"]
        config["target_duration_minutes"] = float(duration_minutes)
        bible = config.setdefault("visual_bible", {})
        bible["aspect_ratio"] = aspect_ratio
        bible["width"], bible["height"] = (1920, 1080) if aspect_ratio == "16:9" else (1080, 1920)
        reusable = config.setdefault("reusable_cta", {})
        for key in ("master_clip_path", "midroll_stinger_path"):
            original = reusable.get(key)
            if original:
                reusable[key] = str(Path("channels") / target / "assets" / "reusable" / Path(original).name)
        (target_dir / "channel.yaml").write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
        (target_dir / "used_topics.json").write_text(
            json.dumps({"version": 1, "used_topics": []}, indent=2) + "\n", encoding="utf-8")
        load_channel_config(target, repo_root=root)
    except Exception:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise
    return target_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clone and validate an APEX documentary channel.")
    parser.add_argument("--source", default="swc_documentary")
    parser.add_argument("--target", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--niche", required=True)
    parser.add_argument("--primary-lang", choices=("en", "hi"), default="hi")
    parser.add_argument("--aspect-ratio", choices=("16:9", "9:16"), default="16:9")
    parser.add_argument("--duration-minutes", type=float, default=10.0)
    parser.add_argument("--repo-root", type=Path)
    args = parser.parse_args(argv)
    try:
        path = clone_channel(args.source, args.target, args.display_name, args.niche,
            args.primary_lang, args.aspect_ratio, args.duration_minutes, args.repo_root)
        print(json.dumps({"channel_id": args.target, "channel_config": str(path / "channel.yaml")}))
        return 0
    except Exception as exc:
        print(f"APEX channel clone failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
