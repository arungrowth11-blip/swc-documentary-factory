from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

from apex.core.schema import DirectorCheckResult, ShotSpec, VisualBible
from apex.providers.llm.router import FreeTierLLMRouter


class VisionDirectorQA:
    """Keyframe extraction and quota-efficient 2x2 contact-sheet visual review."""

    def __init__(self, *, ffmpeg: Optional[str] = None, ffprobe: Optional[str] = None) -> None:
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg") or ""
        self.ffprobe = ffprobe or shutil.which("ffprobe") or ""

    def extract_keyframe(self, media_path: Path, out_image: Path, *,
                         timestamp_sec: Optional[float] = None) -> Path:
        source, output = Path(media_path), Path(out_image)
        if not source.is_file():
            raise FileNotFoundError(f"Media file does not exist: {source}")
        output.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            with Image.open(source) as image:
                image = ImageOps.exif_transpose(image).convert("RGB")
                image.save(output, format="JPEG" if output.suffix.lower() in {".jpg", ".jpeg"} else None)
            return output
        if source.suffix.lower() not in {".mp4", ".mov", ".webm", ".mkv"}:
            raise ValueError(f"Unsupported keyframe media type: {source.suffix}")
        if not self.ffmpeg:
            raise RuntimeError("ffmpeg is required to extract video keyframes.")
        timestamp = timestamp_sec
        if timestamp is None and self.ffprobe:
            probe = subprocess.run(
                [self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
                capture_output=True, text=True, check=False,
            )
            if probe.returncode == 0:
                try:
                    timestamp = max(0.0, float(probe.stdout.strip()) / 2.0)
                except (ValueError, TypeError):
                    timestamp = 0.5
        if timestamp is None:
            timestamp = 0.5
        if timestamp < 0:
            raise ValueError("timestamp_sec cannot be negative.")
        completed = subprocess.run(
            [self.ffmpeg, "-nostdin", "-y", "-ss", f"{timestamp:.3f}", "-i", str(source),
             "-frames:v", "1", "-vf", "scale=1280:-2", str(output)],
            capture_output=True, text=True, check=False,
        )
        if completed.returncode != 0 or not output.is_file():
            raise RuntimeError(f"ffmpeg keyframe extraction failed: {completed.stderr[-500:]}")
        with Image.open(output) as image:
            image.convert("RGB").save(output, format="JPEG" if output.suffix.lower() in {".jpg", ".jpeg"} else "PNG")
        return output

    @staticmethod
    def _font(size: int) -> ImageFont.ImageFont:
        candidates = [
            Path.cwd() / "assets" / "fonts" / "Inter-Variable.ttf",
            Path.cwd() / "assets" / "fonts" / "Inter.ttf",
        ]
        for candidate in candidates:
            if candidate.is_file():
                try:
                    return ImageFont.truetype(str(candidate), size=size)
                except OSError:
                    continue
        return ImageFont.load_default()

    def build_contact_sheet_2x2(self, items: list[tuple[str, Path]], out_path: Path,
                                tile_size: tuple[int, int] = (640, 360)) -> Path:
        if not 1 <= len(items) <= 4:
            raise ValueError("A 2x2 contact sheet requires between one and four images.")
        width, height = tile_size
        if width < 160 or height < 100:
            raise ValueError("tile_size is too small for legible labels and visual review.")
        label_height = max(34, int(height * 0.12))
        sheet = Image.new("RGB", (width * 2, (height + label_height) * 2), (11, 13, 16))
        draw = ImageDraw.Draw(sheet)
        font = self._font(max(16, label_height // 2))
        for index, (shot_id, path) in enumerate(items):
            source = Path(path)
            if not source.is_file():
                raise FileNotFoundError(f"Contact-sheet image not found: {source}")
            with Image.open(source) as image:
                tile = ImageOps.fit(image.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS)
            x = (index % 2) * width
            y = (index // 2) * (height + label_height)
            sheet.paste(tile, (x, y))
            draw.rectangle((x, y + height, x + width, y + height + label_height), fill=(11, 13, 16))
            draw.text((x + 14, y + height + 7), f"[{index + 1}] {shot_id}", font=font, fill=(212, 175, 55))
        output = Path(out_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(output, format="JPEG", quality=92, optimize=True)
        return output

    @staticmethod
    def _advisory_failure(reason: str) -> DirectorCheckResult:
        text = ("Vision review unavailable: " + reason.strip())[:500]
        if len(text) < 10:
            text = "Vision review unavailable; retry or use fallback quality gate."
        return DirectorCheckResult(
            no_watermark_or_logo=False,
            no_deformed_anatomy_or_gibberish_text=False,
            matches_narration_and_mood=False,
            matches_visual_bible_palette=False,
            sharp_and_cinematic_framing=False,
            fix_instruction=text,
        )

    def audit_shots_in_batches(self, shots: list[ShotSpec], media_paths: dict[str, Path],
                               visual_bible: VisualBible, router: FreeTierLLMRouter,
                               work_dir: Path) -> dict[str, DirectorCheckResult]:
        results: dict[str, DirectorCheckResult] = {}
        root = Path(work_dir)
        root.mkdir(parents=True, exist_ok=True)
        eligible = [shot for shot in shots if shot.shot_id in media_paths]
        missing = [shot for shot in shots if shot.shot_id not in media_paths]
        for shot in missing:
            results[shot.shot_id] = self._advisory_failure("no candidate media path was supplied")
        for batch_no in range(0, len(eligible), 4):
            batch = eligible[batch_no:batch_no + 4]
            image_items: list[tuple[str, Path]] = []
            descriptions: list[str] = []
            try:
                for shot in batch:
                    frame = self.extract_keyframe(
                        Path(media_paths[shot.shot_id]),
                        root / "keyframes" / f"{shot.shot_id}.jpg",
                    )
                    image_items.append((shot.shot_id, frame))
                    descriptions.append(f"{shot.shot_id}: {shot.narration_en}")
                sheet = self.build_contact_sheet_2x2(
                    image_items, root / "contact_sheets" / f"vision_{batch_no // 4 + 1:03d}.jpg",
                )
                # Router requires a four-panel grid. Unused cells are padded with the last valid panel
                # and marked explicitly so the model still receives a single 2x2 image request.
                while len(descriptions) < 4:
                    descriptions.append("PADDING PANEL: ignore; duplicate of preceding contact-sheet panel")
                audited = router.audit_image_grid(
                    sheet.read_bytes(), "image/jpeg", descriptions, visual_bible,
                )
                if len(audited) != 4:
                    raise ValueError("Vision router returned a result count other than four.")
                for index, shot in enumerate(batch):
                    results[shot.shot_id] = audited[index]
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                for shot in batch:
                    results[shot.shot_id] = self._advisory_failure(reason)
        return results
