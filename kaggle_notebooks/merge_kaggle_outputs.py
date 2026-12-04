"""Merge Kaggle render outputs into the GitHub Actions working package."""

import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from factory.upload_gate import director_upload_blockers


def merge_outputs(output_root, package_dir, config_path):
    output_root = Path(output_root).resolve()
    package_dir = Path(package_dir).resolve()
    config_path = Path(config_path).resolve()
    videos = sorted(output_root.rglob("SWC_FINAL_video.mp4"))
    if not videos:
        raise FileNotFoundError("Kaggle output does not contain SWC_FINAL_video.mp4")
    source_package = videos[0].parent
    for filename in ("director_review_full.json", "director_gate.json"):
        if not (source_package / filename).is_file():
            raise FileNotFoundError(f"Kaggle output is missing {filename}")
    package_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(videos[0], package_dir / videos[0].name)
    for filename in (
        "director_review_full.json",
        "director_gate.json",
        "sound_design_cues.json",
        "compliance_final.json",
        "compliance_report.json",
        "compliance_summary.md",
    ):
        source = source_package / filename
        if source.is_file():
            shutil.copy2(source, package_dir / filename)
    thumbnails = source_package / "thumbnails"
    if thumbnails.is_dir():
        target = package_dir / "thumbnails"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(thumbnails, target)

    config = yaml.safe_load(config_path.read_text(encoding="utf-8-sig")) or {}
    review = json.loads(
        (package_dir / "director_review_full.json").read_text(encoding="utf-8-sig")
    )
    upload_config = config.get("upload", {})
    blockers = director_upload_blockers(
        review,
        minimum_score=upload_config.get("minimum_director_score", 80),
        minimum_compliance_score=upload_config.get("minimum_compliance_score"),
    )
    return not blockers, blockers


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--package-dir", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        approved, blockers = merge_outputs(
            args.output_root, args.package_dir, args.config
        )
    except (OSError, ValueError, yaml.YAMLError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Could not merge Kaggle outputs: {exc}\n")
    for blocker in blockers:
        print(f"Director gate: BLOCKED: {blocker}")
    if approved:
        print("Director gate: APPROVED")
    print(f"Director approval: {'true' if approved else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
