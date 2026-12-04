"""Offline self-checks for the maintained SWC Factory pipeline."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FACTORY = ROOT / "factory"
sys.path.insert(0, str(FACTORY))

from v13 import STAGES
from errors import FactoryError
from validate import validate_config


CORE_FILES = (
    FACTORY / "v13.py",
    FACTORY / "validate.py",
    FACTORY / "errors.py",
    FACTORY / "factory_logging.py",
    FACTORY / "cache.py",
    FACTORY / "resilience.py",
    FACTORY / "verify_factory.py",
)
STAGE_FILES = (
    "01_generate_script.py",
    "01e_convert_ai_to_graphics.py",
    "08b_generate_graphics_universal.py",
    "02b_generate_english_voice.py",
    "05b_multi_source_downloader.py",
    "05e_fix_missing_14.py",
    "06_build_mapping.py",
    "map_force.py",
    "20b_srt_english.py",
    "21b_srt_hindi.py",
    "07c_assemble_buyborrowdie.py",
    "10b_v6_final.py",
    "14_director_review.py",
    "16c_quick_thumbnail.py",
    "shorts_v2.py",
    "shorts_meta.py",
)


def verify(run_tests=True):
    failures = []
    for config_path in sorted(FACTORY.glob("config*.yaml")):
        try:
            with config_path.open("r", encoding="utf-8-sig") as stream:
                validate_config(yaml.safe_load(stream), config_path)
            print(f"PASS config: {config_path.relative_to(ROOT)}")
        except (OSError, yaml.YAMLError, FactoryError, ValueError) as exc:
            failures.append(f"Invalid config {config_path}: {exc}")
            print(f"FAIL config: {config_path}: {exc}")

    compile_files = [*CORE_FILES, *(ROOT / "scripts" / name for name in STAGE_FILES)]
    compile_files.append(ROOT / "scripts" / "20_srt_from_script.py")
    missing = [path for path in compile_files if not path.is_file()]
    if missing:
        failures.extend(f"Missing source file: {path}" for path in missing)
    else:
        result = subprocess.run(
            [sys.executable, "-m", "py_compile", *(str(path) for path in compile_files)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.returncode:
            failures.append(f"Compilation failed:\n{result.stderr}")
            print(f"FAIL compile:\n{result.stderr}")
        else:
            print(f"PASS compile: {len(compile_files)} maintained Python files")

    disk_free_gib = shutil.disk_usage(ROOT).free / 1024 ** 3
    print(f"{'PASS' if disk_free_gib >= 5 else 'FAIL'} disk: {disk_free_gib:.2f} GiB free (5 GiB minimum)")
    if disk_free_gib < 5:
        failures.append("Less than 5 GiB is free on the workspace drive")

    if run_tests:
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=ROOT,
            check=False,
        )
        if result.returncode:
            failures.append("Unit test suite failed")
        else:
            print("PASS tests: full unittest suite")

    print(f"Pipeline stages registered: {len(STAGES)}")
    print(f"Offline verification: {'FAILED' if failures else 'PASSED'}")
    return not failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="Skip the unit test suite (config, syntax, and disk checks still run)",
    )
    args = parser.parse_args()
    return 0 if verify(run_tests=not args.skip_tests) else 1


if __name__ == "__main__":
    raise SystemExit(main())
