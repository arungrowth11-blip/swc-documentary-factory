from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _slug(value: str) -> str:
    result = re.sub(r"[^a-z0-9-]+", "-", str(value).casefold()).strip("-")
    if not result:
        raise ValueError("Kaggle slug cannot be empty.")
    return result[:40].strip("-")


def prepare_kaggle_dataset_metadata(bundle_dir: Path, kaggle_username: str, channel_id: str) -> Path:
    username = str(kaggle_username).strip()
    if not username or not re.fullmatch(r"[A-Za-z0-9_-]+", username):
        raise ValueError("A valid Kaggle username is required.")
    slug = f"{username}/apex-bundle-{_slug(channel_id)}"
    metadata = {
        "title": f"APEX documentary bundle — {channel_id}",
        "id": slug,
        "licenses": [{"name": "CC0-1.0"}],
        "isPrivate": True,
    }
    root = Path(bundle_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "dataset-metadata.json"
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def prepare_kaggle_kernel_metadata(kernel_dir: Path, kaggle_username: str, channel_id: str,
                                   dataset_slug: str) -> Path:
    username = str(kaggle_username).strip()
    if not username or not re.fullmatch(r"[A-Za-z0-9_-]+", username):
        raise ValueError("A valid Kaggle username is required.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", str(dataset_slug)):
        raise ValueError("dataset_slug must have the form username/dataset-name.")
    root = Path(kernel_dir)
    root.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1] / "kaggle_worker" / "kaggle_entry.py"
    if not source.is_file():
        raise FileNotFoundError(f"Kaggle entrypoint is missing: {source}")
    shutil.copy2(source, root / "kaggle_entry.py")
    metadata = {
        "id": f"{username}/apex-worker-{_slug(channel_id)}",
        "title": f"APEX GPU worker — {channel_id}",
        "code_file": "kaggle_entry.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [str(dataset_slug)],
    }
    path = root / "kernel-metadata.json"
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _run(command: list[str], *, cwd: Path, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=str(cwd), capture_output=True, text=True, check=check)


def push_bundle_and_launch_kernel(bundle_dir: Path, kernel_dir: Path, kaggle_username: str,
                                  channel_id: str) -> dict[str, Any]:
    bundle = Path(bundle_dir).resolve()
    kernel = Path(kernel_dir).resolve()
    if not bundle.is_dir():
        raise FileNotFoundError(f"Kaggle bundle directory does not exist: {bundle}")
    if not os.environ.get("KAGGLE_KEY") or not os.environ.get("KAGGLE_USERNAME"):
        raise RuntimeError("Kaggle CLI credentials must be configured in the GitHub runner environment.")
    dataset_meta = prepare_kaggle_dataset_metadata(bundle, kaggle_username, channel_id)
    dataset = json.loads(dataset_meta.read_text(encoding="utf-8"))["id"]
    kernel_meta = prepare_kaggle_kernel_metadata(kernel, kaggle_username, channel_id, dataset)
    for root in (bundle, kernel):
        from apex.core.phase_a_runner import assert_bundle_secret_free
        assert_bundle_secret_free(root)
    version = _run(["kaggle", "datasets", "version", "-p", str(bundle), "-m", "APEX Phase A bundle refresh"], cwd=bundle)
    if version.returncode != 0:
        create = _run(["kaggle", "datasets", "create", "-p", str(bundle)], cwd=bundle)
        if create.returncode != 0:
            raise RuntimeError("Kaggle dataset version/create failed: " + (create.stderr or create.stdout)[-1600:])
    pushed = _run(["kaggle", "kernels", "push", "-p", str(kernel)], cwd=kernel)
    if pushed.returncode != 0:
        raise RuntimeError("Kaggle kernel push failed: " + (pushed.stderr or pushed.stdout)[-1600:])
    kernel_slug = json.loads(kernel_meta.read_text(encoding="utf-8"))["id"]
    return {
        "dataset_slug": dataset,
        "kernel_slug": kernel_slug,
        "dispatched_at": datetime.now(timezone.utc).isoformat(),
    }


def check_kernel_status(kernel_slug: str) -> str:
    result = _run(["kaggle", "kernels", "status", str(kernel_slug)], cwd=Path.cwd())
    output = ((result.stdout or "") + "\n" + (result.stderr or "")).casefold()
    if re.search(r"\b(queued|queue|pending)\b", output):
        return "queued"
    if re.search(r"\b(running|in_progress|in progress)\b", output):
        return "running"
    if re.search(r"\b(complete|completed|success|succeeded)\b", output):
        return "complete"
    if re.search(r"\b(error|failed|failure|cancelled|canceled)\b", output) or result.returncode not in (0,):
        return "error"
    return "unknown"


def download_kernel_outputs(kernel_slug: str, dest_dir: Path) -> Path:
    destination = Path(dest_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    result = _run(["kaggle", "kernels", "output", str(kernel_slug), "-p", str(destination)], cwd=destination)
    if result.returncode != 0:
        raise RuntimeError("Kaggle kernel output download failed: " + (result.stderr or result.stdout)[-1600:])
    summary = destination / "kaggle_run_summary.json"
    if not summary.is_file():
        raise FileNotFoundError("Kaggle output did not contain kaggle_run_summary.json.")
    parsed = json.loads(summary.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict) or not parsed.get("project_id"):
        raise ValueError("kaggle_run_summary.json is missing a valid project_id.")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Push a secret-free APEX bundle and dispatch its Kaggle GPU worker.")
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument("--kernel-dir", type=Path, required=True)
    parser.add_argument("--kaggle-username", default=os.environ.get("KAGGLE_USERNAME", ""))
    parser.add_argument("--channel-id", required=True)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(push_bundle_and_launch_kernel(args.bundle_dir, args.kernel_dir,
            args.kaggle_username, args.channel_id), ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"APEX Kaggle dispatch failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
