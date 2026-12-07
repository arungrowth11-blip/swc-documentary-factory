"""Kaggle entry point for SWC render, thumbnail, and Director stages."""

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

RENDER_WORKER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(RENDER_WORKER_DIR.parent))


def _safe_extract(archive, destination):
    destination = Path(destination).resolve()
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            target = (destination / member.filename).resolve()
            if target != destination and destination not in target.parents:
                raise ValueError(f"Unsafe path in render package: {member.filename}")
        source.extractall(destination)


def _find_archive(input_root):
    archives = sorted(Path(input_root).rglob("swc_payload.zip"))
    if not archives:
        raise FileNotFoundError(
            f"No swc_payload.zip found under Kaggle input directory {input_root}"
        )
    return archives[0]


def _kaggle_environment():
    if os.environ.get("GEMINI_API_KEY"):
        return
    from kaggle_secrets import UserSecretsClient

    api_key = UserSecretsClient().get_secret("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is missing. Add it to Kaggle Secrets before running."
        )
    os.environ["GEMINI_API_KEY"] = api_key


def _probe_encoders():
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Could not inspect FFmpeg encoders: {result.stderr[-1000:]}")
    nvenc_listed = "h264_nvenc" in result.stdout
    gpu = subprocess.run(
        ["nvidia-smi", "-L"],
        capture_output=True,
        text=True,
        check=False,
    )
    print(f"GPU detected: {gpu.returncode == 0 and bool(gpu.stdout.strip())}")
    print(f"FFmpeg h264_nvenc listed: {nvenc_listed}")
    print("FFmpeg libx264 listed: " + ("libx264" in result.stdout))


def _director_gate(package_dir, config):
    from factory.upload_gate import director_upload_blockers

    report_path = package_dir / "director_review_full.json"
    if not report_path.is_file():
        raise FileNotFoundError(f"Director report is missing: {report_path}")
    review = json.loads(report_path.read_text(encoding="utf-8-sig"))
    upload_config = config.get("upload", {})
    blockers = director_upload_blockers(
        review,
        minimum_score=upload_config.get("minimum_director_score", 80),
        minimum_compliance_score=upload_config.get("minimum_compliance_score"),
    )
    result = {
        "approved": not blockers,
        "blockers": blockers,
        "report": "director_review_full.json",
    }
    (package_dir / "director_gate.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    for blocker in blockers:
        print(f"Director gate: BLOCKED: {blocker}")
    if not blockers:
        print("Director gate: APPROVED")
    return not blockers


def main():
    input_root = Path(os.environ.get("SWC_KAGGLE_INPUT_DIR", "/kaggle/input"))
    output_root = Path(os.environ.get("SWC_KAGGLE_OUTPUT_DIR", "/kaggle/working"))
    workspace = output_root / "swc-render-workspace"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    archives = sorted(Path(input_root).rglob("swc_payload.zip"))
    if archives:
        _safe_extract(archives[0], workspace)
        repo_root = workspace / "swc"
    else:
        manifests = sorted(Path(input_root).rglob("swc-kaggle-manifest.json"))
        if not manifests:
            raise FileNotFoundError(f"No swc_payload.zip or swc-kaggle-manifest.json found under {input_root}")
        repo_root = manifests[0].parent
    manifest_path = repo_root / "swc-kaggle-manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Render package manifest is missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    package_dir = (repo_root / manifest["package_dir"]).resolve()
    config_path = (repo_root / manifest["config_file"]).resolve()
    if repo_root not in package_dir.parents or repo_root not in config_path.parents:
        raise ValueError("Render package manifest contains an out-of-workspace path")
    if not package_dir.is_dir() or not config_path.is_file():
        raise FileNotFoundError("Render package is missing its package directory or config")

    sys.path.insert(0, str(repo_root))
    _kaggle_environment()
    _probe_encoders()
    requirements = repo_root / "requirements.txt"
    if requirements.is_file():
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r", str(requirements)],
            check=True,
        )
    import yaml

    env = os.environ.copy()
    env.update({
        "SWC_CONFIG_PATH": str(config_path),
        "SWC_TOPIC_SLUG": manifest["topic_slug"],
        "SWC_PACKAGE_DIR": str(package_dir),
        "SWC_WORKING_DIR": str(repo_root / "working"),
        "SWC_SCRIPTS_DIR": str(repo_root / "scripts"),
        "SWC_VAULT_DIR": str(repo_root / "vault"),
        "SWC_MUSIC_DIR": str(repo_root / "vault" / "music"),
        "SWC_ENV_FILE": str(repo_root / "config" / ".env"),
        "SWC_UPLOAD_YOUTUBE": "false",
        "SWC_FFMPEG_THREADS": str(os.cpu_count() or 2),
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    for stage in (6, 7, 8):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "factory.v13",
                str(config_path),
                "--stage",
                str(stage),
            ],
            cwd=repo_root,
            env=env,
            check=True,
        )

    config = yaml.safe_load(config_path.read_text(encoding="utf-8-sig")) or {}
    _director_gate(package_dir, config)
    output_package = output_root / "swc_render_output" / package_dir.name
    output_package.mkdir(parents=True, exist_ok=True)
    required_outputs = (
        "SWC_FINAL_video.mp4",
        "director_review_full.json",
        "director_gate.json",
    )
    for filename in required_outputs:
        source = package_dir / filename
        if not source.is_file() or source.stat().st_size == 0:
            raise FileNotFoundError(f"Required render output is missing: {source}")
        shutil.copy2(source, output_package / filename)
    for filename in (
        "sound_design_cues.json",
        "compliance_final.json",
        "compliance_report.json",
        "compliance_summary.md",
    ):
        source = package_dir / filename
        if source.is_file():
            shutil.copy2(source, output_package / filename)
    thumbnails = package_dir / "thumbnails"
    if thumbnails.is_dir():
        shutil.copytree(thumbnails, output_package / "thumbnails", dirs_exist_ok=True)
    print(f"Render outputs written to {output_package}")


if __name__ == "__main__":
    main()
