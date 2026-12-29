from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Iterable


class ShotCheckpointStore:
    """Atomic per-shot output/metadata persistence with content-hash validation."""

    SHOT_ID_RE = re.compile(r"^S\d{3}$")

    def __init__(self, work_dir: Path) -> None:
        self.work_dir = Path(work_dir)
        self.rendered_dir = self.work_dir / "rendered_shots"
        self.rendered_dir.mkdir(parents=True, exist_ok=True)

    def _paths(self, shot_id: str) -> tuple[Path, Path]:
        if not self.SHOT_ID_RE.fullmatch(str(shot_id)):
            raise ValueError(f"Invalid shot ID: {shot_id!r}")
        return self.rendered_dir / f"{shot_id}.mp4", self.rendered_dir / f"{shot_id}.done.json"

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def is_shot_done(self, shot_id: str, expected_input_hash: str) -> bool:
        video, marker = self._paths(shot_id)
        if not video.is_file() or video.stat().st_size <= 0 or not marker.is_file():
            return False
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            return (
                data.get("shot_id") == shot_id
                and data.get("input_hash") == expected_input_hash
                and data.get("sha256") == self._sha256(video)
                and float(data.get("duration_sec", 0)) > 0
                and bool(data.get("engine_used"))
            )
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def mark_shot_done(self, shot_id: str, mp4_path: Path, metadata: dict[str, Any]) -> Path:
        destination, marker = self._paths(shot_id)
        source = Path(mp4_path)
        if not source.is_file() or source.stat().st_size <= 0:
            raise ValueError(f"Cannot checkpoint an absent or empty shot clip: {source}")
        if source.resolve() != destination.resolve():
            temporary_video = destination.with_suffix(".mp4.tmp")
            shutil.copy2(source, temporary_video)
            temporary_video.replace(destination)
        digest = self._sha256(destination)
        required = {"engine_used", "input_hash", "duration_sec"}
        missing = required - set(metadata)
        if missing:
            raise ValueError(f"Checkpoint metadata missing required fields: {', '.join(sorted(missing))}")
        payload = {
            **metadata,
            "shot_id": shot_id,
            "sha256": digest,
            "duration_sec": float(metadata["duration_sec"]),
        }
        temporary_marker = marker.with_suffix(".done.json.tmp")
        temporary_marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary_marker.replace(marker)
        return marker

    def invalidate_shot(self, shot_id: str) -> None:
        video, marker = self._paths(shot_id)
        video.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)

    def get_resume_summary(self, shot_ids: Iterable[str], expected_hashes: dict[str, str] | None = None) -> dict[str, Any]:
        ids = list(shot_ids)
        completed = [shot_id for shot_id in ids if self.is_shot_done(
            shot_id, (expected_hashes or {}).get(shot_id, "")
        )]
        remaining = [shot_id for shot_id in ids if shot_id not in completed]
        return {
            "total": len(ids), "completed_count": len(completed), "remaining_count": len(remaining),
            "completed": completed, "remaining": remaining,
        }
