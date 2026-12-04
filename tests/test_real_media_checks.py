"""Integration tests for the real Phase 3A media and source validators."""

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory.validate import (
    validate_audio_mix,
    validate_audio_mix_advisory,
    validate_color_grade,
    validate_color_grade_advisory,
    validate_copyright_safety,
    validate_copyright_safety_advisory,
    validate_compliance,
    validate_final_compliance,
    validate_graphics_language,
    validate_graphics_language_advisory,
)


FIXTURE_DIR = Path(__file__).parent / "fixtures"
HAS_IMAGE_DEPS = bool(importlib.util.find_spec("PIL") and importlib.util.find_spec("numpy"))


def _run_ffmpeg(args):
    result = subprocess.run(
        [shutil.which("ffmpeg") or "ffmpeg", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "FFmpeg failed")[-500:])


class AudioMixValidatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise unittest.SkipTest("FFmpeg is unavailable")
        cls.temp = tempfile.TemporaryDirectory(prefix="swc-audio-check-", dir=FIXTURE_DIR)
        cls.directory = Path(cls.temp.name)
        try:
            base = [
                "-f", "lavfi", "-i", "color=c=gray:s=64x64:d=2",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "96k", "-shortest", "-y",
            ]
            _run_ffmpeg([
                *base[:8], "-af", "volume=5dB", *base[8:],
                str(cls.directory / "tone_neg16lufs_2s.mp4"),
            ])
            _run_ffmpeg([
                *base[:8], "-af", "volume=11dB", *base[8:],
                str(cls.directory / "tone_neg10lufs_2s.mp4"),
            ])
            _run_ffmpeg([
                "-f", "lavfi", "-i", "color=c=gray:s=64x64:d=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y",
                str(cls.directory / "silent_2s.mp4"),
            ])
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            cls.temp.cleanup()
            raise unittest.SkipTest(f"Could not generate audio fixtures: {exc}") from exc

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    def test_audio_mix_accepts_valid(self):
        self.assertEqual(validate_audio_mix(self.directory / "tone_neg16lufs_2s.mp4"), (True, []))

    def test_audio_mix_rejects_invalid(self):
        passed, errors = validate_audio_mix(self.directory / "tone_neg10lufs_2s.mp4")
        self.assertFalse(passed)
        self.assertTrue(any("LUFS" in error for error in errors))

    def test_audio_mix_missing_video(self):
        passed, errors = validate_audio_mix(self.directory / "missing.mp4")
        self.assertFalse(passed)
        self.assertTrue(errors)

    def test_audio_mix_no_audio_stream(self):
        passed, errors = validate_audio_mix(self.directory / "silent_2s.mp4")
        self.assertFalse(passed)
        self.assertTrue(any("audio" in error.casefold() or "stream" in error.casefold()
                            for error in errors))

    def test_audio_mix_advisory_backward_compat(self):
        assembly = {"music_volume": 0.18, "music_target_db": -15}
        self.assertEqual(validate_audio_mix(assembly), validate_audio_mix_advisory(assembly))

    def test_audio_mix_advisory_does_not_gate_unless_fail_fast(self):
        config = {
            "assembly": {"music_volume": 0.5, "music_target_db": -15},
            "validation": {
                "check_audio_mix": True,
                "check_audio_mix_advisory": True,
                "fail_fast": False,
            },
        }
        self.assertEqual(validate_compliance({}, config), (True, []))
        config["validation"]["fail_fast"] = True
        self.assertFalse(validate_compliance({}, config)[0])

    def test_final_compliance_uses_real_audio_check(self):
        config = {"validation": {
            "check_audio_mix_real": True,
            "check_audio_mix_advisory": False,
        }}
        passed, errors = validate_final_compliance(
            {}, self.directory / "tone_neg16lufs_2s.mp4", config)
        self.assertTrue(passed, errors)


@unittest.skipUnless(HAS_IMAGE_DEPS, "Pillow and numpy are required for frame analysis")
class ColorGradeValidatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg"):
            raise unittest.SkipTest("FFmpeg is unavailable")
        cls.temp = tempfile.TemporaryDirectory(prefix="swc-color-check-", dir=FIXTURE_DIR)
        cls.directory = Path(cls.temp.name)
        patterns = {
            "warm_cinematic_2s.mp4": "0xA06040",
            "cold_tinted_2s.mp4": "0x4060A0",
        }
        try:
            for name, base_color in patterns.items():
                _run_ffmpeg([
                    "-f", "lavfi", "-i",
                    f"color=c={base_color}:s=320x180:d=2",
                    "-vf",
                    "drawbox=x=0:y=0:w=160:h=90:color=0x201010:t=fill,"
                    "drawbox=x=160:y=90:w=160:h=90:color=0xFFE0A0:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y",
                    str(cls.directory / name),
                ])
            _run_ffmpeg([
                "-f", "lavfi", "-i", "color=c=black:s=320x180:d=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y",
                str(cls.directory / "black_2s.mp4"),
            ])
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            cls.temp.cleanup()
            raise unittest.SkipTest(f"Could not generate color fixtures: {exc}") from exc

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    def test_color_grade_accepts_valid(self):
        passed, errors = validate_color_grade(self.directory / "warm_cinematic_2s.mp4")
        self.assertEqual((passed, errors), (True, []))

    def test_color_grade_rejects_cold(self):
        passed, errors = validate_color_grade(self.directory / "cold_tinted_2s.mp4")
        self.assertFalse(passed)
        self.assertTrue(any("cool tone" in error for error in errors))

    def test_color_grade_rejects_dark(self):
        passed, errors = validate_color_grade(self.directory / "black_2s.mp4")
        self.assertFalse(passed)
        self.assertTrue(any("brightness" in error for error in errors))

    def test_color_grade_missing_file(self):
        passed, errors = validate_color_grade(self.directory / "missing.mp4")
        self.assertFalse(passed)
        self.assertTrue(errors)

    def test_color_grade_advisory_backward_compat(self):
        assembly = {"color_grade": {"contrast": 1.2, "saturation": 1.05, "brightness": 0}}
        self.assertEqual(validate_color_grade(assembly), validate_color_grade_advisory(assembly))

    def test_final_compliance_uses_real_color_check(self):
        config = {"validation": {
            "check_color_grade_real": True,
            "check_color_grade_advisory": False,
        }}
        passed, errors = validate_final_compliance(
            {}, self.directory / "warm_cinematic_2s.mp4", config)
        self.assertTrue(passed, errors)


class GraphicsFileValidatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="swc-graphics-check-", dir=FIXTURE_DIR)
        self.directory = Path(self.temp.name)
        (self.directory / "shot_001.png").write_bytes(b"fixture")
        (self.directory / "shot_002.mp4").write_bytes(b"fixture")
        self.package = {
            "shotlist": [
                {"shot_id": "shot_001", "source": "graphic", "graphic_type": "source_card",
                 "graphic_description": "A source card", "renderer": "pil"},
                {"shot_id": "shot_002", "source": "graphic", "graphic_type": "bar_chart",
                 "graphic_description": "A bar chart", "renderer": "pil"},
            ]
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_graphics_accepts_all_rendered(self):
        self.assertEqual(validate_graphics_language(self.package, self.directory), (True, []))

    def test_graphics_rejects_missing_file(self):
        package = {
            "shotlist": [*self.package["shotlist"],
                         {"shot_id": "shot_003", "source": "graphic",
                          "graphic_type": "comparison",
                          "graphic_description": "A comparison", "renderer": "pil"}]
        }
        passed, errors = validate_graphics_language(package, self.directory)
        self.assertFalse(passed)
        self.assertTrue(any("shot_003" in error for error in errors))

    def test_graphics_ignores_non_graphic_sources_with_graphic_metadata(self):
        package = {
            "shotlist": [
                {"shot_id": "pixabay_clip", "source": "pixabay",
                 "graphic_type": "concept"},
                {"shot_id": "ai_clip", "source": "ai",
                 "graphic_type": "concept"},
            ]
        }
        self.assertEqual(validate_graphics_language(package, self.directory), (True, []))

    def test_graphics_ignores_missing_directory_without_graphic_shots(self):
        package = {"shotlist": [{"shot_id": "clip", "source": "pixabay"}]}
        missing_directory = self.directory / "not-created"
        self.assertEqual(
            validate_graphics_language(package, missing_directory), (True, [])
        )

    def test_graphics_accepts_visualkit_files_by_index_or_saved_path(self):
        visualkit_dir = self.directory / "visualkit_output"
        visualkit_dir.mkdir()
        saved_path = visualkit_dir / "visual_001_vk.mp4"
        saved_path.write_bytes(b"fixture")
        (visualkit_dir / "visual_003_vk.mp4").write_bytes(b"fixture")
        (visualkit_dir / "visual_004_final.mp4").write_bytes(b"fixture")
        package = {
            "shotlist": [
                {"shot_id": "stock_clip", "source": "pixabay", "graphic_type": "none"},
                {
                    "shot_id": "saved_visualkit",
                    "source": "graphic",
                    "graphic_type": "source_card",
                    "graphic_description": "A saved visualkit source card",
                    "visual_file": str(saved_path),
                },
                {
                    "shot_id": "indexed_visualkit",
                    "source": "graphic",
                    "graphic_type": "summary",
                    "graphic_description": "A visualkit summary",
                },
                {
                    "shot_id": "prefixed_visualkit",
                    "source": "graphic",
                    "graphic_type": "concept",
                    "graphic_description": "A visualkit concept",
                },
            ]
        }

        self.assertEqual(
            validate_graphics_language(package, self.directory), (True, [])
        )

    def test_graphics_advisory_backward_compat(self):
        self.assertEqual(validate_graphics_language_advisory(self.package), (True, []))

    def test_graphics_empty_shotlist(self):
        passed, errors = validate_graphics_language({"shotlist": []}, self.directory)
        self.assertFalse(passed)
        self.assertTrue(errors)

    def test_final_compliance_uses_rendered_graphic_files(self):
        (self.directory / "graphics_output").mkdir()
        (self.directory / "graphics_output" / "shot_001.png").write_bytes(b"fixture")
        (self.directory / "graphics_output" / "shot_002.mp4").write_bytes(b"fixture")
        config = {"validation": {
            "check_graphics_files_real": True,
            "check_graphics_language_advisory": False,
        }}
        passed, errors = validate_final_compliance(
            self.package, self.directory / "placeholder.mp4", config)
        self.assertTrue(passed, errors)


class CopyrightMappingValidatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="swc-copyright-check-", dir=FIXTURE_DIR)
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def _load_mapping(self, name):
        return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))

    def test_copyright_accepts_clean_mapping(self):
        self.assertEqual(
            validate_copyright_safety({}, self._load_mapping("clips_mapping_clean.json")),
            (True, []),
        )

    def test_copyright_rejects_youtube_source(self):
        passed, errors = validate_copyright_safety(
            {}, self._load_mapping("clips_mapping_blocked.json"))
        self.assertFalse(passed)
        self.assertTrue(any("youtube" in error.casefold() for error in errors))

    def test_copyright_flags_unclear_source(self):
        passed, errors = validate_copyright_safety(
            {}, self._load_mapping("clips_mapping_unclear.json"))
        self.assertFalse(passed)
        self.assertTrue(any("unclear" in error.casefold() for error in errors))

    def test_copyright_advisory_fallback(self):
        package = {"shotlist": [{"source": "pixabay"}]}
        self.assertEqual(
            validate_copyright_safety(package),
            validate_copyright_safety_advisory(package),
        )

    def test_final_compliance_reads_real_clip_mapping(self):
        mapping_path = self.directory / "clips_mapping.json"
        mapping_path.write_text(
            (FIXTURE_DIR / "clips_mapping_clean.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        config = {"validation": {
            "check_copyright_real": True,
            "check_copyright_advisory": False,
        }}
        passed, errors = validate_final_compliance(
            {}, self.directory / "placeholder.mp4", config)
        self.assertTrue(passed, errors)


if __name__ == "__main__":
    unittest.main()
