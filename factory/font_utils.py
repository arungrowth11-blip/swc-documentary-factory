"""Cross-platform font discovery for bundled assets and common system fonts."""

import os
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


def find_font_path(family="sans", bold=False):
    family = str(family).strip().lower()
    if family in {"serif", "georgia", "times", "playfair", "lora"}:
        bundled = ("PlayfairDisplay-Variable.ttf", "Lora-Variable.ttf")
        system_names = (
            ("georgiab.ttf", "timesbd.ttf", "DejaVuSerif-Bold.ttf",
             "LiberationSerif-Bold.ttf", "NotoSerif-Bold.ttf")
            if bold else
            ("georgia.ttf", "times.ttf", "DejaVuSerif.ttf",
             "LiberationSerif-Regular.ttf", "NotoSerif-Regular.ttf")
        )
    else:
        bundled = ("Inter-Variable.ttf",)
        system_names = (
            ("arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf",
             "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf")
            if bold else
            ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf",
             "LiberationSans-Regular.ttf", "NotoSans-Regular.ttf")
        )

    candidates = [REPO_ROOT / "assets" / "fonts" / name for name in bundled]
    if os.name == "nt":
        candidates.extend(Path("C:/Windows/Fonts") / name for name in system_names)
    else:
        system_font_dirs = (
            Path("/usr/share/fonts/truetype"),
            Path("/usr/share/fonts/opentype"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".fonts",
            Path.home() / ".local" / "share" / "fonts",
        )
        candidates.extend(
            font_path
            for directory in system_font_dirs
            if directory.is_dir()
            for name in system_names
            for font_path in directory.rglob(name)
        )

    return next((candidate for candidate in candidates if candidate.is_file()), None)
