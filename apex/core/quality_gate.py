from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image

from apex.core.schema import VisualBible


class MasterQualityGate:
    """Hard gate for dimensions, frame rate, streams, duration sync, black bars, and audio safety."""

    def __init__(self, *, ffmpeg: Optional[str] = None, ffprobe: Optional[str] = None) -> None:
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg") or ""
        self.ffprobe = ffprobe or shutil.which("ffprobe") or ""
        if not self.ffmpeg or not self.ffprobe:
            raise RuntimeError("MasterQualityGate requires both ffmpeg and ffprobe.")

    def _run(self, command: list[str]) -> subprocess.CompletedProcess:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            raise RuntimeError(f"QC subprocess failed: {completed.stderr[-1200:]}")
        return completed

    @staticmethod
    def _fraction(value: str) -> float:
        try:
            if "/" in value:
                numerator, denominator = value.split("/", 1)
                return float(numerator) / float(denominator)
            return float(value)
        except (ValueError, ZeroDivisionError):
            return 0.0

    @staticmethod
    def _mean_luminance(image: np.ndarray) -> float:
        pixels = image.astype(np.float32)
        return float(np.mean(0.2126 * pixels[..., 0] + 0.7152 * pixels[..., 1] + 0.0722 * pixels[..., 2]))

    def _black_bar_report(self, video: Path, duration: float) -> dict[str, Any]:
        timestamps = [duration * ratio for ratio in (0.10, 0.30, 0.50, 0.70, 0.90)]
        frame_reports: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="apex_qc_frames_") as temp_dir:
            for index, timestamp in enumerate(timestamps, start=1):
                frame = Path(temp_dir) / f"edge_{index}.png"
                completed = subprocess.run(
                    [self.ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-ss", f"{timestamp:.3f}",
                     "-i", str(video), "-frames:v", "1", str(frame)],
                    capture_output=True, text=True, check=False,
                )
                if completed.returncode != 0 or not frame.is_file():
                    frame_reports.append({"timestamp_sec": timestamp, "extracted": False})
                    continue
                with Image.open(frame) as source:
                    rgb = np.asarray(source.convert("RGB"), dtype=np.uint8)
                height, width = rgb.shape[:2]
                border_y, border_x = max(1, int(height * 0.03)), max(1, int(width * 0.03))
                edges = {
                    "top": self._mean_luminance(rgb[:border_y, :, :]),
                    "bottom": self._mean_luminance(rgb[-border_y:, :, :]),
                    "left": self._mean_luminance(rgb[:, :border_x, :]),
                    "right": self._mean_luminance(rgb[:, -border_x:, :]),
                }
                frame_reports.append({"timestamp_sec": timestamp, "extracted": True,
                    "edge_mean_luminance": {key: round(value, 3) for key, value in edges.items()},
                    "full_bleed": all(value > 3.0 for value in edges.values())})
        good = sum(bool(item.get("full_bleed")) for item in frame_reports)
        return {"passed": good >= 3, "good_frames": good, "required_good_frames": 3,
            "samples": frame_reports}

    def _audio_report(self, video: Path) -> dict[str, Any]:
        completed = subprocess.run(
            [self.ffmpeg, "-nostdin", "-hide_banner", "-i", str(video), "-vn",
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, check=False,
        )
        combined = completed.stderr + "\n" + completed.stdout
        mean_match = re.search(r"mean_volume:[ \t]*(-?inf|-?[\d.]+)[ \t]*dB", combined)
        peak_match = re.search(r"max_volume:[ \t]*(-?inf|-?[\d.]+)[ \t]*dB", combined)
        def numeric(match: Any) -> Optional[float]:
            if not match:
                return None
            try:
                return float(match.group(1))
            except ValueError:
                return float("-inf") if match.group(1).casefold() == "-inf" else None
        mean_value, max_value = numeric(mean_match), numeric(peak_match)
        passed = completed.returncode == 0 and mean_value is not None and max_value is not None and mean_value > -45.0 and max_value <= 0.0
        return {"passed": passed, "mean_volume_db": mean_value, "max_volume_db": max_value,
            "diagnostics": combined[-1600:]}

    def audit_final_master(self, video_path: Path, expected_duration_sec: float,
                           visual_bible: VisualBible, target_lufs: float = -14.0) -> dict[str, Any]:
        video = Path(video_path)
        report_path = video.parent / "master_qc_report.json"
        report: dict[str, Any] = {
            "video_path": str(video), "expected_duration_sec": float(expected_duration_sec),
            "target_lufs": float(target_lufs), "passed": False, "checks": {}, "failures": [], "metrics": {},
        }
        try:
            if not video.is_file() or video.stat().st_size <= 0:
                raise FileNotFoundError(f"Master video is missing or empty: {video}")
            data = json.loads(self._run([
                self.ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video),
            ]).stdout)
            streams = data.get("streams", [])
            video_stream = next((item for item in streams if item.get("codec_type") == "video"), None)
            audio_stream = next((item for item in streams if item.get("codec_type") == "audio"), None)
            if video_stream is None or audio_stream is None:
                raise ValueError("Master must contain both video and audio streams.")
            width, height = int(video_stream.get("width", 0)), int(video_stream.get("height", 0))
            fps = self._fraction(str(video_stream.get("avg_frame_rate", video_stream.get("r_frame_rate", "0/1"))))
            video_duration = float(video_stream.get("duration") or data.get("format", {}).get("duration") or 0)
            audio_duration = float(audio_stream.get("duration") or data.get("format", {}).get("duration") or 0)
            drift = abs(video_duration - audio_duration)
            expected_drift = abs(max(video_duration, audio_duration) - expected_duration_sec)
            channels = int(audio_stream.get("channels", 0))
            dimension_pass = width == visual_bible.width and height == visual_bible.height
            fps_pass = abs(fps - visual_bible.fps) <= 0.5
            sync_pass = drift <= 1.0 and expected_drift <= 1.0
            audio_stream_pass = channels >= 2
            report["metrics"].update({
                "width": width, "height": height, "fps": round(fps, 4),
                "video_duration_sec": round(video_duration, 4), "audio_duration_sec": round(audio_duration, 4),
                "av_drift_sec": round(drift, 4), "expected_duration_drift_sec": round(expected_drift, 4),
                "audio_channels": channels, "file_size_bytes": video.stat().st_size,
            })
            report["checks"].update({
                "dimensions": dimension_pass, "frame_rate": fps_pass,
                "audio_video_sync": sync_pass, "stereo_audio": audio_stream_pass,
            })
            if not dimension_pass:
                report["failures"].append(f"Dimensions {width}x{height} do not match {visual_bible.width}x{visual_bible.height}.")
            if not fps_pass:
                report["failures"].append(f"Frame rate {fps:.3f} is outside {visual_bible.fps} ± 0.5 FPS.")
            if not sync_pass:
                report["failures"].append(f"Audio/video sync or expected-duration drift is too large ({drift:.3f}s / {expected_drift:.3f}s).")
            if not audio_stream_pass:
                report["failures"].append(f"Expected stereo audio; detected {channels} channel(s).")

            black_bars = self._black_bar_report(video, max(video_duration, 0.1))
            report["checks"]["full_bleed_edges"] = black_bars["passed"]
            report["metrics"]["edge_analysis"] = black_bars
            if not black_bars["passed"]:
                report["failures"].append(
                    f"Possible black bars: only {black_bars['good_frames']} of 5 sampled frames have all four 3% edge strips above 3.0 mean luminance."
                )

            audio = self._audio_report(video)
            report["checks"]["audio_non_silence_and_peak"] = audio["passed"]
            report["metrics"]["audio_volume"] = {
                "mean_volume_db": audio["mean_volume_db"], "max_volume_db": audio["max_volume_db"],
            }
            if not audio["passed"]:
                report["failures"].append("Audio is silent/too quiet (mean <= -45 dB) or exceeds 0 dB peak.")
        except Exception as exc:
            report["failures"].append(f"{type(exc).__name__}: {exc}")
            report["checks"]["probe_and_analysis"] = False
        report["passed"] = not report["failures"] and all(bool(value) for value in report["checks"].values())
        temporary = report_path.with_name(report_path.name + ".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(report_path)
        report["report_path"] = str(report_path)
        return report
