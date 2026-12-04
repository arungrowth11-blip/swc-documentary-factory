"""Offline acceptance, rejection, and edge fixtures for Phase 4 rules."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from factory.validate import (
    validate_attribution,
    validate_copyright_safety,
    validate_financial_terms,
    validate_final_compliance,
    validate_folder_structure,
    validate_graphic_palette,
    validate_motion_design,
    validate_pronunciation,
    validate_sound_design,
    validate_subtitle_style,
    validate_thumbnail_variants,
    validate_typography,
    validate_voice_config,
)


class TestSection10FinancialTerms(unittest.TestCase):
    def test_revenue_is_not_profit(self):
        self.assertTrue(validate_financial_terms("The company reported revenue of $10 billion.")[0])

    def test_confusion_and_empty_text_fail(self):
        for script in ("The company profited $10 billion in revenue.", ""):
            self.assertFalse(validate_financial_terms(script)[0])


class TestSection11Attribution(unittest.TestCase):
    def test_attributed_allegation_passes(self):
        self.assertTrue(validate_attribution("Musk allegedly paid less tax.")[0])

    def test_unattributed_accusation_and_empty_text_fail(self):
        for script in ("Musk is a criminal.", ""):
            self.assertFalse(validate_attribution(script)[0])


class TestSection28SoundDesign(unittest.TestCase):
    CUES_LIST = [
        {"type": "whoosh", "start": 10}, {"type": "whoosh", "start": 20},
        {"type": "riser", "start": 30}, {"type": "impact", "start": 40},
    ]

    def test_audible_cues_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "video.mp4"
            (Path(temp) / "sound_design_cues.json").write_text(
                json.dumps({"renderer": "ffmpeg-lavfi", "configured_cues": self.CUES_LIST,
                            "rendered_cues": self.CUES_LIST}), encoding="utf-8")
            with patch("factory.validate._ffmpeg_peak", return_value=-20):
                self.assertTrue(validate_sound_design(
                    video, {"sound_design": {"minimum_peak_db": -55, "cues": self.CUES_LIST}})[0])

    def test_silent_and_missing_cues_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "video.mp4"
            (Path(temp) / "sound_design_cues.json").write_text(
                json.dumps({"renderer": "ffmpeg-lavfi", "configured_cues": self.CUES_LIST,
                            "rendered_cues": self.CUES_LIST}), encoding="utf-8")
            with patch("factory.validate._ffmpeg_peak", return_value=float("-inf")):
                self.assertFalse(validate_sound_design(
                    video, {"sound_design": {"cues": self.CUES_LIST}})[0])
            self.assertFalse(validate_sound_design(
                video, {"sound_design": {"cues": []}})[0])


class TestSection30VoiceConfig(unittest.TestCase):
    VALID = {"voice": {"name": "en-US-ChristopherNeural", "gender": "male",
                       "age": "mature", "tone": "calm, controlled, deep"}}

    def test_mature_male_voice_passes(self):
        self.assertTrue(validate_voice_config(self.VALID)[0])

    def test_child_or_missing_voice_profile_fails(self):
        child = {"voice": {**self.VALID["voice"], "name": "en-US-AnaNeural"}}
        for config in (child, {"voice": {}}):
            self.assertFalse(validate_voice_config(config)[0])


class TestSection31Pronunciation(unittest.TestCase):
    SCRIPT = "ProPublica reviewed IRS records about Zuckerberg."
    DICTIONARY = {"pronunciation_dictionary": {
        "ProPublica": "Pro-PUB-lica", "IRS": "I-R-S", "Zuckerberg": "ZUCK-er-berg"}}

    def test_required_overrides_pass(self):
        self.assertTrue(validate_pronunciation(self.SCRIPT, self.DICTIONARY)[0])

    def test_missing_and_malformed_dictionary_fail(self):
        for package in ({}, {"pronunciation_dictionary": []}):
            self.assertFalse(validate_pronunciation(self.SCRIPT, package)[0])


class TestSection40FolderStructure(unittest.TestCase):
    def _folder(self, root):
        for name in ("documentary_package.json", "clips_mapping.json", "voice_en.mp3",
                     "subtitles_en.srt", "subtitles_hi.srt"):
            (root / name).write_text("fixture", encoding="utf-8")
        for name in ("graphics_output", "thumbnails"):
            (root / name).mkdir()

    def test_complete_package_folder_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._folder(folder)
            self.assertTrue(validate_folder_structure(folder)[0])

    def test_missing_voice_or_subtitle_folder_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._folder(folder)
            (folder / "voice_en.mp3").unlink()
            self.assertFalse(validate_folder_structure(folder)[0])


class TestSection44Typography(unittest.TestCase):
    def test_approved_font_and_image_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            image_path = Path(temp) / "thumb.jpg"
            Image.new("RGB", (32, 18), "black").save(image_path)
            config = {"typography": {"thumbnail_font": "Inter",
                                     "graphics_fonts": ["Playfair Display", "Arial"]}}
            self.assertTrue(validate_typography(image_path, config)[0])

    def test_banned_font_and_missing_image_fail(self):
        config = {"typography": {"thumbnail_font": "Comic Sans", "graphics_fonts": ["Papyrus"]}}
        self.assertFalse(validate_typography(None, config)[0])
        self.assertFalse(validate_typography("missing.jpg", {"typography": {"thumbnail_font": "Georgia"}})[0])


class TestSection45SubtitleStyle(unittest.TestCase):
    GOOD = "1\n00:00:00,000 --> 00:00:02,000\nThe company reported revenue growth this year\n\n"

    def test_readable_srt_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "subtitles.srt"
            path.write_text(self.GOOD, encoding="utf-8")
            self.assertTrue(validate_subtitle_style(path)[0])

    def test_long_overlapping_or_missing_cues_fail(self):
        bad = ("1\n00:00:00,000 --> 00:00:02,000\n" + "word " * 30 +
               "\n\n2\n00:00:01,000 --> 00:00:03,000\nAnother short cue here today\n")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.srt"
            path.write_text(bad, encoding="utf-8")
            self.assertFalse(validate_subtitle_style(path)[0])
            self.assertFalse(validate_subtitle_style(Path(temp) / "missing.srt")[0])


class TestSection46MotionDesign(unittest.TestCase):
    def test_slow_push_in_passes(self):
        self.assertTrue(validate_motion_design([{"source": "graphic", "camera_movement": "slow push in"}])[0])

    def test_fast_static_and_excessive_zoom_fail(self):
        for shot in ({"source": "graphic", "camera_movement": "fast zoom"},
                     {"source": "graphic", "camera_movement": "static"},
                     {"source": "graphic", "camera_movement": "slow push in", "zoom_end": 1.1}):
            self.assertFalse(validate_motion_design([shot])[0])


class TestSection48GraphicPalette(unittest.TestCase):
    def test_approved_palette_passes(self):
        self.assertTrue(validate_graphic_palette({"graphic_palette": ["black", "gold", "white"]})[0])

    def test_neon_and_incomplete_palette_fail(self):
        for palette in (["black", "gold", "white", "neon pink"], ["black", "gold"]):
            self.assertFalse(validate_graphic_palette({"graphic_palette": palette})[0])


class TestSection51Copyright(unittest.TestCase):
    def test_approved_stock_sources_pass(self):
        package = {"shotlist": [{"source": "pixabay"}, {"source": "graphic"}]}
        self.assertTrue(validate_copyright_safety(package)[0])

    def test_video_url_and_unknown_source_fail(self):
        for shot in ({"source": "youtube.com/watch"}, {"source": "unknown"}):
            self.assertFalse(validate_copyright_safety({"shotlist": [shot]})[0])


class TestSection52ThumbnailVariants(unittest.TestCase):
    NAMES = ("thumbnail_v1.jpg", "thumbnail_v2_person.jpg", "thumbnail_v3_symbol.jpg")

    def test_three_variants_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for name in self.NAMES:
                (folder / name).write_bytes(b"image")
            self.assertTrue(validate_thumbnail_variants(folder)[0])

    def test_missing_or_empty_variant_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for name in self.NAMES:
                (folder / name).write_bytes(b"")
            self.assertFalse(validate_thumbnail_variants(folder)[0])


class TestSection56FinalCompliance(unittest.TestCase):
    def _run(self, text, temp):
        video = Path(temp) / "video.mp4"
        config = {"validation": {"check_financial_terms": True,
                                 "check_final_compliance": True,
                                 "final_compliance_min_percent": 60,
                                 "final_compliance_pass_percent": 80}}
        return validate_final_compliance({"script": {"full_text": text}}, video, config)

    def test_optional_final_rule_checks_are_called(self):
        config = {"validation": {
            "check_truth_rule": True,
            "check_insider_persona": True,
            "check_financial_terms": True,
            "check_financial_context": True,
        }}
        package = {"script": {"full_text": "The company reported revenue."}}
        with tempfile.TemporaryDirectory() as temp:
            with patch("factory.validate.validate_truth_rule", return_value=(True, [])) as truth:
                with patch("factory.validate.validate_insider_persona",
                           return_value=(True, [])) as persona:
                    with patch("factory.validate.validate_financial_terms",
                               return_value=(True, [])) as terms:
                        with patch("factory.validate.validate_financial_context",
                                   return_value=(True, [])) as context:
                            valid, errors = validate_final_compliance(
                                package, Path(temp) / "video.mp4", config)
        self.assertTrue(valid, errors)
        truth.assert_called_once()
        persona.assert_called_once()
        terms.assert_called_once()
        context.assert_called_once()

    def test_eighty_percent_or_higher_passes_and_writes_matrix(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertTrue(self._run("The company reported revenue of ten billion.", temp)[0])
            report = json.loads((Path(temp) / "compliance_final.json").read_text(encoding="utf-8"))
            self.assertEqual(report["score_percent"], 100)
            self.assertEqual(report["matrix"][0]["status"], "pass")

    def test_below_sixty_percent_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertFalse(self._run("The company profited $10 billion in revenue.", temp)[0])


if __name__ == "__main__":
    unittest.main()
