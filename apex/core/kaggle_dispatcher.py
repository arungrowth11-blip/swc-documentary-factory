from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _slug_component(value: str) -> str:
    result = re.sub(r"[^a-z0-9]+", "-", str(value).casefold()).strip("-")
    result = re.sub(r"-{2,}", "-", result)
    if not result:
        raise ValueError("Kaggle slug components must contain at least one ASCII letter or digit.")
    return result


def make_kaggle_slug(prefix: str, channel_id: str, project_id: str) -> str:
    """Build a deterministic Kaggle slug with a project-scoped eight-hex SHA-256 suffix."""
    channel = str(channel_id).strip()
    project = str(project_id).strip()
    if not channel or not project:
        raise ValueError("channel_id and project_id are required for project-scoped Kaggle slugs.")
    base = _slug_component(f"{prefix}-{channel}")
    digest = hashlib.sha256(f"{channel}:{project}".encode("utf-8")).hexdigest()[:8]
    base = base[:41].strip("-")
    if not base:
        raise ValueError("Kaggle slug prefix is empty after sanitization.")
    slug = f"{base}-{digest}"
    if not 6 <= len(slug) <= 50 or not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError("Generated Kaggle slug violates Kaggle's 6–50 character slug constraints.")
    return slug


def make_kaggle_dataset_title(channel_id: str, dataset_slug: str) -> str:
    """Build a readable, project-unique Kaggle title within its 6–50 character limit."""
    channel_label = _slug_component(channel_id)[:30].strip("-").replace("-", " ").title()
    project_suffix = str(dataset_slug).rsplit("-", 1)[-1]
    title = f"APEX {channel_label} {project_suffix}"
    if not 6 <= len(title) <= 50:
        raise ValueError("Generated Kaggle dataset title violates the 6–50 character limit.")
    return title


def make_kaggle_kernel_title(channel_id: str, kernel_slug: str) -> str:
    """Build a readable, project-unique Kaggle kernel title within 6–50 characters."""
    channel_label = _slug_component(channel_id)[:30].strip("-").replace("-", " ").title()
    project_suffix = str(kernel_slug).rsplit("-", 1)[-1]
    title = f"APEX GPU {channel_label} {project_suffix}"
    if not 6 <= len(title) <= 50:
        raise ValueError("Generated Kaggle kernel title violates the 6–50 character limit.")
    return title


def prepare_kaggle_dataset_metadata(bundle_dir: Path, kaggle_username: str, channel_id: str,
                                    project_id: str) -> Path:
    username = str(kaggle_username).strip()
    if not username or not re.fullmatch(r"[A-Za-z0-9_-]+", username):
        raise ValueError("A valid Kaggle username is required.")
    slug = make_kaggle_slug("apex-b", channel_id, project_id)
    metadata = {
        "title": make_kaggle_dataset_title(channel_id, slug),
        "id": f"{username}/{slug}",
        "licenses": [{"name": "other"}],
        "isPrivate": True,
    }
    root = Path(bundle_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "dataset-metadata.json"
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def prepare_kaggle_kernel_metadata(kernel_dir: Path, kaggle_username: str, channel_id: str,
                                   dataset_slug: str, project_id: str) -> Path:
    username = str(kaggle_username).strip()
    if not username or not re.fullmatch(r"[A-Za-z0-9_-]+", username):
        raise ValueError("A valid Kaggle username is required.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[a-z0-9-]{6,50}", str(dataset_slug)):
        raise ValueError("dataset_slug must have the form username/kaggle-slug (6–50 lowercase characters).")
    root = Path(kernel_dir)
    root.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1] / "kaggle_worker" / "kaggle_entry.py"
    if not source.is_file():
        raise FileNotFoundError(f"Kaggle entrypoint is missing: {source}")
    shutil.copy2(source, root / "kaggle_entry.py")
    kernel_slug = make_kaggle_slug("apex-w", channel_id, project_id)
    metadata = {
        "id": f"{username}/{kernel_slug}",
        "title": make_kaggle_kernel_title(channel_id, kernel_slug),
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
                                  channel_id: str, project_id: str) -> dict[str, Any]:
    bundle = Path(bundle_dir).resolve()
    kernel = Path(kernel_dir).resolve()
    project = str(project_id).strip()
    channel = str(channel_id).strip()
    if not project or not channel:
        raise ValueError("project_id and channel_id are required for a unique Kaggle dispatch.")
    if not bundle.is_dir():
        raise FileNotFoundError(f"Kaggle bundle directory does not exist: {bundle}")
    manifest_path = bundle / "bundle_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("Kaggle bundle must contain bundle_manifest.json.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if str(manifest.get("project_id", "")).strip() != project:
        raise ValueError("project_id does not match the Kaggle bundle manifest.")
    if str(manifest.get("channel", "")).strip() != channel:
        raise ValueError("channel_id does not match the Kaggle bundle manifest.")
    if not os.environ.get("KAGGLE_KEY") or not os.environ.get("KAGGLE_USERNAME"):
        raise RuntimeError("Kaggle CLI credentials must be configured in the GitHub runner environment.")
    if os.environ.get("KAGGLE_USERNAME", "").strip().casefold() != str(kaggle_username).strip().casefold():
        raise RuntimeError("KAGGLE_USERNAME does not match the requested Kaggle username.")
    from apex.core.phase_a_runner import assert_bundle_secret_free
    assert_bundle_secret_free(bundle)
    dataset_meta = prepare_kaggle_dataset_metadata(bundle, kaggle_username, channel, project)
    dataset_slug = json.loads(dataset_meta.read_text(encoding="utf-8"))["id"]
    kernel_meta = prepare_kaggle_kernel_metadata(kernel, kaggle_username, channel, dataset_slug, project)
    assert_bundle_secret_free(kernel)
    version = _run(["kaggle", "datasets", "version", "-p", str(bundle), "-m",
                    f"APEX Phase A bundle refresh {project}"], cwd=bundle)
    dataset_created = False
    if version.returncode != 0:
        create = _run(["kaggle", "datasets", "create", "-p", str(bundle)], cwd=bundle)
        if create.returncode != 0:
            raise RuntimeError("Kaggle dataset version/create failed: " + (create.stderr or create.stdout)[-1600:])
        dataset_created = True

    kernel_push_command = ["kaggle", "kernels", "push", "-p", str(kernel)]
    pushed = _run(kernel_push_command, cwd=kernel)
    if dataset_created:
        # A newly created private dataset can take a short time to become visible
        # to the Kaggle kernel API. Retry the same kernel update, not a new slug.
        for retry in range(1, 4):
            if pushed.returncode == 0:
                break
            time.sleep(12)
            pushed = _run(kernel_push_command, cwd=kernel)
    if pushed.returncode != 0:
        raise RuntimeError("Kaggle kernel push failed after dataset indexing retries: "
                           + (pushed.stderr or pushed.stdout)[-1600:])
    kernel_slug = json.loads(kernel_meta.read_text(encoding="utf-8"))["id"]
    return {
        "project_id": project,
        "channel_id": channel,
        "dataset_slug": dataset_slug,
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
    parser.add_argument("--project-id", required=True)
    args = parser.parse_args(argv)
    try:
        result = push_bundle_and_launch_kernel(
            args.bundle_dir, args.kernel_dir, args.kaggle_username, args.channel_id, args.project_id
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"APEX Kaggle dispatch failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
