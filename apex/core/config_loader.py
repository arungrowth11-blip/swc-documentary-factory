from __future__ import annotations

from pathlib import Path
from typing import Union

import yaml

from apex.core.schema import ChannelConfig


def load_channel_config(channel_id_or_path: Union[str, Path], repo_root: Optional[Path] = None) -> ChannelConfig:
    """Load and strictly validate a channel YAML file without hardcoded OS paths."""
    candidate = Path(channel_id_or_path)
    if candidate.suffix in {".yaml", ".yml"} and candidate.exists():
        yaml_path = candidate
    else:
        base = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]
        yaml_path = base / "channels" / str(channel_id_or_path) / "channel.yaml"

    if not yaml_path.exists():
        raise FileNotFoundError(f"Channel config not found: {yaml_path}")

    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid YAML root in {yaml_path}; expected mapping.")
    return ChannelConfig.model_validate(raw)
