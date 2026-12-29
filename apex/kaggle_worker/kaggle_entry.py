from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


KAGGLE_INPUT = Path("/kaggle/input")
KAGGLE_WORKING = Path("/kaggle/working")
KAGGLE_TMP = Path("/kaggle/tmp")


def _run(command: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def _find_bundle(input_root: Path = KAGGLE_INPUT) -> Path:
    if not input_root.is_dir():
        raise FileNotFoundError(f"Kaggle input mount is missing: {input_root}")
    matches: list[Path] = []
    for manifest in input_root.glob("*/bundle_manifest.json"):
        root = manifest.parent
        if (root / "master_timeline.json").is_file() and (root / "channel_config.json").is_file():
            matches.append(root)
    if not matches:
        for manifest in input_root.rglob("bundle_manifest.json"):
            root = manifest.parent
            if (root / "master_timeline.json").is_file() and (root / "channel_config.json").is_file():
                matches.append(root)
    unique = sorted(set(path.resolve() for path in matches))
    if len(unique) != 1:
        raise RuntimeError(f"Expected exactly one mounted APEX bundle; found {len(unique)}: {[str(x) for x in unique]}")
    return unique[0]


def _configure_caches() -> None:
    KAGGLE_TMP.mkdir(parents=True, exist_ok=True)
    hf = KAGGLE_TMP / "hf_cache"
    torch = KAGGLE_TMP / "torch_cache"
    hf.mkdir(parents=True, exist_ok=True)
    torch.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(hf)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(hf / "hub")
    os.environ["TORCH_HOME"] = str(torch)
    os.environ["HF_HUB_CACHE"] = str(hf / "hub")
    os.environ["HF_DATASETS_CACHE"] = str(hf / "datasets")
    os.environ["PIP_CACHE_DIR"] = str(KAGGLE_TMP / "pip_cache")
    (KAGGLE_TMP / "pip_cache").mkdir(parents=True, exist_ok=True)
    legacy_cache = Path.home() / ".cache"
    legacy_cache.mkdir(parents=True, exist_ok=True)
    for name, target in (("huggingface", hf), ("torch", torch)):
        link = legacy_cache / name
        if link.is_symlink():
            if link.resolve() == target.resolve():
                continue
            link.unlink()
        elif link.exists():
            if link.is_dir():
                if not any(target.iterdir()):
                    shutil.copytree(link, target, dirs_exist_ok=True)
                shutil.rmtree(link)
            else:
                link.unlink()
        link.symlink_to(target, target_is_directory=True)


def _ensure_packages() -> None:
    packages = {"pydantic": "pydantic>=2.7,<3", "yaml": "PyYAML>=6,<7",
        "httpx": "httpx>=0.27,<1", "tenacity": "tenacity>=8.3,<10",
        "PIL": "Pillow>=10.3,<12", "numpy": "numpy>=1.26,<3"}
    missing = [spec for module, spec in packages.items() if importlib.util.find_spec(module) is None]
    if missing:
        result = _run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *missing], timeout=600)
        if result.returncode != 0:
            raise RuntimeError("Could not install required APEX runtime packages: " + result.stderr[-1400:])


def _hardware_telemetry() -> dict[str, Any]:
    gpu_name = ""
    gpu_memory_mb = 0
    try:
        result = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], timeout=15)
        if result.returncode == 0 and result.stdout.strip():
            parts = [part.strip() for part in result.stdout.splitlines()[0].split(",", 1)]
            gpu_name = parts[0]
            if len(parts) > 1:
                digits = "".join(character for character in parts[1] if character.isdigit())
                gpu_memory_mb = int(digits) if digits else 0
    except (OSError, subprocess.TimeoutExpired, ValueError):
        gpu_name = ""
    torch_gpu = ""
    try:
        import torch
        if torch.cuda.is_available():
            torch_gpu = torch.cuda.get_device_name(0)
            if not gpu_memory_mb:
                gpu_memory_mb = int(torch.cuda.get_device_properties(0).total_memory / (1024 ** 2))
    except (ImportError, RuntimeError, ValueError):
        torch_gpu = ""
    ffmpeg_result = _run(["ffmpeg", "-version"], timeout=15)
    ffmpeg_version = (ffmpeg_result.stdout.splitlines() or ["unavailable"])[0]
    nvenc_result = _run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
        "color=c=black:s=64x64:d=0.1", "-frames:v", "1", "-c:v", "h264_nvenc", "-f", "null", "-"
    ], timeout=20)
    disks: dict[str, Any] = {}
    for label, path in (("working", KAGGLE_WORKING), ("tmp", KAGGLE_TMP)):
        path.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(path)
        disks[label] = {"total_bytes": usage.total, "free_bytes": usage.free}
    return {
        "gpu_name": gpu_name or torch_gpu or "unavailable",
        "gpu_vram_total_mb": gpu_memory_mb,
        "disk": disks,
        "ffmpeg_version": ffmpeg_version,
        "h264_nvenc_probe_passed": nvenc_result.returncode == 0,
    }


def _relative(path: Path, root: Path = KAGGLE_WORKING) -> str:
    return str(path.resolve().relative_to(root.resolve()))


def _copy_subtitles(bundle_dir: Path, timeline: dict[str, Any], output_dir: Path) -> dict[str, str]:
    target_dir = output_dir / "subtitles"
    target_dir.mkdir(parents=True, exist_ok=True)
    copied: dict[str, str] = {}
    for language, track in timeline.get("tracks", {}).items():
        raw = track.get("subtitle_path")
        if not raw:
            continue
        source = Path(raw)
        if not source.is_absolute():
            source = bundle_dir / source
        if source.is_file():
            target = target_dir / f"{language}{source.suffix or '.srt'}"
            shutil.copy2(source, target)
            copied[language] = _relative(target)
    return copied


def run_entrypoint(bundle_dir: Path | None = None, fix_shot: str = "") -> int:
    started = time.monotonic()
    KAGGLE_WORKING.mkdir(parents=True, exist_ok=True)
    output_dir = KAGGLE_WORKING / "apex_output"
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {}
    telemetry: dict[str, Any] = {}
    result: dict[str, Any] = {}
    error = ""
    try:
        _configure_caches()
        telemetry = _hardware_telemetry()
        if telemetry.get("gpu_name") in {"", "unavailable"}:
            raise RuntimeError("Kaggle GPU was not detected. Confirm enable_gpu is true on the submitted kernel.")
        _ensure_packages()
        root = Path(bundle_dir).resolve() if bundle_dir else _find_bundle()
        manifest_path = root / "bundle_manifest.json"
        timeline_path = root / "master_timeline.json"
        if not manifest_path.is_file() or not timeline_path.is_file():
            raise FileNotFoundError("Mounted dataset must include bundle_manifest.json and master_timeline.json.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
        licenses_source = root / "licenses_manifest.json"
        if not licenses_source.is_file():
            raise FileNotFoundError("Secret-free Kaggle bundle is missing licenses_manifest.json.")
        licenses_payload = json.loads(licenses_source.read_text(encoding="utf-8"))
        if licenses_payload.get("project_id") != manifest.get("project_id"):
            raise ValueError("licenses_manifest.json project_id does not match bundle_manifest.json.")
        licenses_output = output_dir / "licenses_manifest.json"
        shutil.copy2(licenses_source, licenses_output)
        apex_src = root / "apex_src"
        if not (apex_src / "apex" / "__init__.py").is_file():
            raise FileNotFoundError("Secret-free apex_src/apex package is missing from the Kaggle bundle.")
        sys.path.insert(0, str(apex_src))
        existing_pythonpath = os.environ.get("PYTHONPATH", "")
        os.environ["PYTHONPATH"] = str(apex_src) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
        from apex.kaggle_worker.worker import KaggleCinemaWorker
        fix_id = str(fix_shot or manifest.get("fix_shot_id") or "")
        worker = KaggleCinemaWorker(root, output_dir, repo_root=root)
        result = worker.run(fix_shot=fix_id or None)
        qc_path = Path(result["master_qc_report"])
        qc = json.loads(qc_path.read_text(encoding="utf-8"))
        masters = result.get("masters", {})
        thumbnail_paths = sorted(path for path in (output_dir / "thumbnails").glob("thumb_v*.jpg") if path.is_file())
        subtitle_paths = _copy_subtitles(root, timeline, output_dir)
        fallbacks = [
            {"shot_id": row.get("shot_id"), "engine_used": row.get("engine_used")}
            for row in result.get("renders", []) if row.get("fallback_used")
        ]
        encoder_name, _encoder_args = worker.finisher.detect_video_encoder()
        nvenc_used = encoder_name == "h264_nvenc"
        outputs = {
            "APEX_MASTER_EN.mp4": _relative(Path(masters["en"])) if masters.get("en") else "",
            "APEX_MASTER_HI.mp4": _relative(Path(masters["hi"])) if masters.get("hi") else "",
            "preview_20s.mp4": _relative(Path(masters["preview"])) if masters.get("preview") else "",
            "thumbnails": [_relative(path) for path in thumbnail_paths],
            "master_qc_report.json": _relative(qc_path),
            "licenses_manifest.json": _relative(licenses_output),
            "subtitles": subtitle_paths,
            "reusable_cache": [_relative(Path(path)) for path in result.get("reusable_cta_cache", []) if Path(path).is_file()],
            "render_manifest.json": _relative(output_dir / "render_manifest.json"),
        }
        summary = {
            "project_id": result.get("project_id", manifest.get("project_id", timeline.get("project_id", ""))),
            "channel_id": result.get("channel_id", manifest.get("channel", timeline.get("channel_id", ""))),
            "topic": result.get("topic", timeline.get("topic", manifest.get("topic", ""))),
            "gpu_name": telemetry.get("gpu_name", "unavailable"),
            "gpu_vram_total_mb": telemetry.get("gpu_vram_total_mb", 0),
            "nvenc_probe_passed": telemetry.get("h264_nvenc_probe_passed", False),
            "nvenc_used": nvenc_used,
            "qc_passed": qc.get("passed") is True,
            "elapsed_sec": round(time.monotonic() - started, 2),
            "fallbacks_used": fallbacks,
            "outputs": outputs,
            "telemetry": telemetry,
            "status": result.get("status", "complete"),
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        summary = {
            "project_id": manifest.get("project_id", ""),
            "channel_id": manifest.get("channel", ""),
            "gpu_name": telemetry.get("gpu_name", "unavailable"),
            "nvenc_used": False,
            "qc_passed": False,
            "elapsed_sec": round(time.monotonic() - started, 2),
            "fallbacks_used": [],
            "outputs": {},
            "telemetry": telemetry,
            "status": "error",
            "error": error,
        }
    finally:
        shutil.rmtree(output_dir / "apex_work", ignore_errors=True)
        for intermediate in (
            output_dir / "video_master.mp4",
            output_dir / "audio_en_4track.m4a",
            output_dir / "audio_hi_4track.m4a",
        ):
            intermediate.unlink(missing_ok=True)
        for source_frame in (output_dir / "thumbnails").glob("thumb_source_*.jpg"):
            source_frame.unlink(missing_ok=True)
        (KAGGLE_WORKING / "kaggle_run_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary.get("qc_passed") is True else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="APEX Kaggle 16 GB GPU documentary worker entrypoint.")
    parser.add_argument("--bundle-dir", type=Path)
    parser.add_argument("--fix-shot", default="")
    args = parser.parse_args(argv)
    return run_entrypoint(args.bundle_dir, args.fix_shot)


if __name__ == "__main__":
    raise SystemExit(main())
