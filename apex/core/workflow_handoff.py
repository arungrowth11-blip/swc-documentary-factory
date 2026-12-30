from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping


DISPATCH_FIELDS = ("project_id", "channel_id", "dataset_slug", "kernel_slug", "dispatched_at")
REQUIRED_MASTER_OUTPUTS = (
    "APEX_MASTER_EN.mp4", "preview_20s.mp4",
    "master_qc_report.json", "licenses_manifest.json",
)


def _read_object(path: Path, label: str) -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{label} is missing: {source}")
    value = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object.")
    return value


def _write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(dict(payload), handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(target)
    return target


def _required(payload: Mapping[str, Any], key: str, label: str) -> str:
    value = str(payload.get(key) or "").strip()
    if not value:
        raise ValueError(f"{label} is missing required field {key!r}.")
    return value


def validate_dispatch_record(
    dispatch: Mapping[str, Any],
    bundle_manifest: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Validate the Phase A bundle -> Kaggle dispatch JSON contract."""
    if not isinstance(dispatch, Mapping):
        raise ValueError("The Kaggle dispatch record must be a JSON object.")
    normalized = {key: _required(dispatch, key, "Kaggle dispatch record") for key in DISPATCH_FIELDS}
    for key in ("dataset_slug", "kernel_slug"):
        if not re.fullmatch(r"[A-Za-z0-9_-]+/[a-z0-9-]{6,50}", normalized[key]):
            raise ValueError(f"Kaggle dispatch field {key!r} is not a valid username/slug.")
    try:
        datetime.fromisoformat(normalized["dispatched_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Kaggle dispatch field 'dispatched_at' is not ISO-8601.") from exc
    if bundle_manifest is not None:
        project = _required(bundle_manifest, "project_id", "Phase A bundle manifest")
        channel = _required(bundle_manifest, "channel", "Phase A bundle manifest")
        if normalized["project_id"] != project:
            raise ValueError("Kaggle dispatch project_id does not match bundle_manifest.json.")
        if normalized["channel_id"] != channel:
            raise ValueError("Kaggle dispatch channel_id does not match bundle_manifest.json.")
    return normalized


def validate_dispatch_files(
    dispatch_path: Path,
    *,
    bundle_manifest_path: Path | None = None,
    output_path: Path | None = None,
) -> dict[str, str]:
    record = _read_object(dispatch_path, "Kaggle dispatch JSON")
    manifest = _read_object(bundle_manifest_path, "Phase A bundle manifest") if bundle_manifest_path else None
    normalized = validate_dispatch_record(record, manifest)
    if output_path is not None:
        _write_json(output_path, normalized)
    return normalized


def _safe_relative_output(value: Any, label: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"Kaggle output path {label!r} is empty.")
    normalized = raw.replace("\\", "/")
    path = PurePosixPath(normalized)
    raw_parts = normalized.split("/")
    if (
        path.is_absolute()
        or re.match(r"^[A-Za-z]:/", normalized)
        or any(part in {"", ".", ".."} for part in raw_parts)
    ):
        raise ValueError(f"Kaggle output path {label!r} must be a safe relative path.")
    return normalized


def _summary_paths(summary: Mapping[str, Any]) -> list[str]:
    outputs = summary.get("outputs")
    if not isinstance(outputs, dict):
        raise ValueError("kaggle_run_summary.json outputs must be a JSON object.")
    paths = [_safe_relative_output(outputs.get(key), key) for key in REQUIRED_MASTER_OUTPUTS]
    thumbnails = outputs.get("thumbnails")
    if not isinstance(thumbnails, list) or len(thumbnails) < 3:
        raise ValueError("Kaggle output must include at least three thumbnail paths.")
    paths.extend(_safe_relative_output(item, f"thumbnails[{i}]") for i, item in enumerate(thumbnails))
    subtitles = outputs.get("subtitles", {})
    if isinstance(subtitles, dict):
        for language, value in subtitles.items():
            if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)?", str(language).casefold()):
                raise ValueError(f"Unsupported subtitle language key: {language!r}.")
            paths.append(_safe_relative_output(value, f"subtitles.{language}"))
    elif isinstance(subtitles, list):
        paths.extend(_safe_relative_output(item, f"subtitles[{i}]") for i, item in enumerate(subtitles))
    else:
        raise ValueError("Kaggle output subtitles must be a language-to-path object or a path list.")
    reusable = outputs.get("reusable_cache", [])
    if not isinstance(reusable, list):
        raise ValueError("Kaggle output reusable_cache must be a list.")
    paths.extend(_safe_relative_output(item, f"reusable_cache[{i}]") for i, item in enumerate(reusable))
    return paths


def validate_kaggle_run_summary(summary: Mapping[str, Any], dispatch: Mapping[str, Any]) -> dict[str, Any]:
    """Validate Phase C summary identity, QC state, and required output contract."""
    record = validate_dispatch_record(dispatch)
    if str(summary.get("project_id") or "").strip() != record["project_id"]:
        raise ValueError("Kaggle output project_id does not match this release's dispatch.")
    if str(summary.get("channel_id") or "").strip() != record["channel_id"]:
        raise ValueError("Kaggle output channel_id does not match this release's dispatch.")
    if summary.get("qc_passed") is not True:
        raise ValueError("Kaggle output did not pass master QC.")
    _summary_paths(summary)
    return dict(summary)


def download_and_validate_kaggle_output(dispatch_path: Path, output_dir: Path) -> Path:
    """Download this release's kernel output, validate it, then create the Phase C gate marker."""
    dispatch = validate_dispatch_files(dispatch_path)
    from apex.core.kaggle_dispatcher import download_kernel_outputs

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    # A previous attempt must not leave a success marker if this validation fails.
    (destination / ".validated").unlink(missing_ok=True)
    summary_path = download_kernel_outputs(dispatch["kernel_slug"], destination)
    summary = _read_object(summary_path, "Kaggle run summary")
    validate_kaggle_run_summary(summary, dispatch)
    for relative in _summary_paths(summary):
        asset = destination / Path(relative)
        if not asset.is_file() or asset.stat().st_size <= 0:
            raise FileNotFoundError(f"Kaggle output asset is missing or empty: {relative}")
    _write_json(destination / ".validated", {
        "project_id": dispatch["project_id"],
        "channel_id": dispatch["channel_id"],
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "qc_passed": True,
    })
    return summary_path


def attach_dispatch_identity(summary_path: Path, dispatch_path: Path) -> dict[str, Any]:
    summary = _read_object(summary_path, "Kaggle run summary")
    dispatch = validate_dispatch_files(dispatch_path)
    for key in ("project_id", "channel_id"):
        current = str(summary.get(key) or "").strip()
        if current and current != dispatch[key]:
            raise ValueError(f"Kaggle run summary {key} conflicts with phase_a_dispatch.json.")
        summary[key] = dispatch[key]
    _write_json(summary_path, summary)
    return summary


def write_delivery_complete_marker(summary_path: Path, output_path: Path) -> dict[str, Any]:
    summary = _read_object(summary_path, "Kaggle run summary")
    if summary.get("qc_passed") is not True:
        raise ValueError("Cannot create delivery_complete.json unless qc_passed is true.")
    project = _required(summary, "project_id", "Kaggle run summary")
    channel = _required(summary, "channel_id", "Kaggle run summary")
    outputs = summary.get("outputs")
    if not isinstance(outputs, dict):
        raise ValueError("Kaggle run summary outputs must be a JSON object.")
    _summary_paths(summary)
    assets = [
        key for key in (
            "APEX_MASTER_EN.mp4", "APEX_MASTER_HI.mp4", "preview_20s.mp4",
            "master_qc_report.json", "licenses_manifest.json",
        ) if str(outputs.get(key) or "").strip()
    ]
    assets.extend(f"thumbnail:{Path(str(item)).name}" for item in outputs.get("thumbnails", []))
    subtitles = outputs.get("subtitles", {})
    if isinstance(subtitles, dict):
        assets.extend(f"subtitle:{language}" for language in subtitles)
    elif isinstance(subtitles, list):
        assets.extend(f"subtitle:{Path(str(item)).name}" for item in subtitles)
    marker = {
        "status": "complete",
        "project_id": project,
        "channel_id": channel,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "qc_passed": True,
        "asset_names": assets,
    }
    _write_json(output_path, marker)
    return marker


def write_delivery_failure_marker(
    path: Path, *, status: str, release_tag: str, reason: str
) -> dict[str, str]:
    if status not in {"error", "delivery_failed"}:
        raise ValueError("Failure marker status must be 'error' or 'delivery_failed'.")
    release, message = str(release_tag).strip(), str(reason).strip()
    if not release or not message:
        raise ValueError("Failure marker requires a release_tag and a non-empty reason.")
    marker = {
        "status": status,
        "release_tag": release,
        "failed_at": datetime.now(timezone.utc).isoformat(),
        "reason": message,
    }
    _write_json(path, marker)
    return marker


def build_youtube_metadata(summary: Mapping[str, Any], language: str) -> dict[str, Any]:
    project = _required(summary, "project_id", "Kaggle run summary")
    channel = _required(summary, "channel_id", "Kaggle run summary")
    lang = str(language).strip().casefold()
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)?", lang):
        raise ValueError("YouTube language must be a valid language code.")
    topic = str(summary.get("topic") or project).strip()
    return {
        "title": f"{topic} | Investigative Documentary ({lang.upper()})"[:100],
        "description": (
            f"{topic}\n\nAn APEX documentary production for channel {channel}. "
            "This upload is saved as a private draft for human review."
        ),
        "tags": ["documentary", "investigation", "finance", "sovereign wealth"],
        "categoryId": "27",
        "project_id": project,
        "channel_id": channel,
        "privacyStatus": "private",
    }


def list_subtitle_entries(summary: Mapping[str, Any]) -> list[tuple[str, str]]:
    outputs = summary.get("outputs")
    if not isinstance(outputs, dict):
        raise ValueError("Kaggle run summary outputs must be a JSON object.")
    subtitles = outputs.get("subtitles", {})
    entries: list[tuple[str, str]] = []
    if isinstance(subtitles, dict):
        items = subtitles.items()
    elif isinstance(subtitles, list):
        items = (
            (Path(str(item)).name.split(".", 1)[0], item)
            for item in subtitles
        )
    else:
        raise ValueError("Kaggle output subtitles must be a language-to-path object or a path list.")
    for language, value in items:
        lang = str(language).strip().casefold()
        if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)?", lang):
            raise ValueError(f"Unsupported subtitle language key: {language!r}.")
        entries.append((lang, _safe_relative_output(value, f"subtitles.{language}")))
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the APEX Phase A / Kaggle / release handoff.")
    commands = parser.add_subparsers(dest="command", required=True)

    dispatch_cmd = commands.add_parser("validate-dispatch")
    dispatch_cmd.add_argument("--dispatch-cli", type=Path, required=True)
    dispatch_cmd.add_argument("--bundle-manifest", type=Path, required=True)
    dispatch_cmd.add_argument("--output", type=Path, required=True)

    release_cmd = commands.add_parser("validate-release-dispatch")
    release_cmd.add_argument("--dispatch-json", type=Path, required=True)

    failure_cmd = commands.add_parser("write-failure-marker")
    failure_cmd.add_argument("--path", type=Path, required=True)
    failure_cmd.add_argument("--status", choices=("error", "delivery_failed"), required=True)
    failure_cmd.add_argument("--release-tag", required=True)
    failure_cmd.add_argument("--reason", required=True)

    output_cmd = commands.add_parser("download-and-validate-kaggle-output")
    output_cmd.add_argument("--dispatch-json", type=Path, required=True)
    output_cmd.add_argument("--output-dir", type=Path, required=True)

    identity_cmd = commands.add_parser("attach-dispatch-identity")
    identity_cmd.add_argument("--summary", type=Path, required=True)
    identity_cmd.add_argument("--dispatch-json", type=Path, required=True)

    complete_cmd = commands.add_parser("write-delivery-complete")
    complete_cmd.add_argument("--summary", type=Path, required=True)
    complete_cmd.add_argument("--output", type=Path, required=True)

    metadata_cmd = commands.add_parser("build-youtube-metadata")
    metadata_cmd.add_argument("--summary", type=Path, required=True)
    metadata_cmd.add_argument("--language", required=True)
    metadata_cmd.add_argument("--output", type=Path, required=True)

    subtitles_cmd = commands.add_parser("list-subtitles")
    subtitles_cmd.add_argument("--summary", type=Path, required=True)

    status_cmd = commands.add_parser("check-kernel-status")
    status_cmd.add_argument("--dispatch-json", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "validate-dispatch":
            result = validate_dispatch_files(
                args.dispatch_cli, bundle_manifest_path=args.bundle_manifest, output_path=args.output
            )
            print(json.dumps(result, ensure_ascii=False))
        elif args.command == "validate-release-dispatch":
            print(json.dumps(validate_dispatch_files(args.dispatch_json), ensure_ascii=False))
        elif args.command == "write-failure-marker":
            print(json.dumps(write_delivery_failure_marker(
                args.path, status=args.status, release_tag=args.release_tag, reason=args.reason
            ), ensure_ascii=False))
        elif args.command == "download-and-validate-kaggle-output":
            print(download_and_validate_kaggle_output(args.dispatch_json, args.output_dir))
        elif args.command == "attach-dispatch-identity":
            result = attach_dispatch_identity(args.summary, args.dispatch_json)
            print(json.dumps({"project_id": result["project_id"], "channel_id": result["channel_id"]}))
        elif args.command == "write-delivery-complete":
            print(json.dumps(write_delivery_complete_marker(args.summary, args.output), ensure_ascii=False))
        elif args.command == "build-youtube-metadata":
            summary = _read_object(args.summary, "Kaggle run summary")
            result = build_youtube_metadata(summary, args.language)
            _write_json(args.output, result)
            print(result["project_id"])
        elif args.command == "list-subtitles":
            summary = _read_object(args.summary, "Kaggle run summary")
            for language, path in list_subtitle_entries(summary):
                print(f"{language}={path}")
        elif args.command == "check-kernel-status":
            dispatch = validate_dispatch_files(args.dispatch_json)
            from apex.core.kaggle_dispatcher import check_kernel_status
            print(check_kernel_status(dispatch["kernel_slug"]))
        return 0
    except Exception as exc:
        print(f"APEX workflow handoff failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
