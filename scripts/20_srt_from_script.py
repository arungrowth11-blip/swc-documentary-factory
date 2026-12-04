"""Compatibility entry point for the maintained English subtitle generator."""

import runpy
from pathlib import Path


if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("20b_srt_english.py")), run_name="__main__")