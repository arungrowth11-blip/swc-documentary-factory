"""Regression checks for honest compliance matrix and Phase 4 wiring."""

import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from factory.errors import StageFailed
from factory.utilities import auto_recover
from factory.validate import (
    FINAL_RULES,
    compute_act_boundaries,
    validate_folder_structure,
    validate_sound_design,
)
from factory.v13 import Factory


ROOT = Path(__file__).resolve().parent.parent


class FinalRuleMatrixTests(unittest.TestCase):
    def test_final_rules_have_unique_sections(self):
        sections = [section for section, _, _ in FINAL_RULES]
        self.assertEqual(len(sections), len(set(sections)))
        self.assertEqual(len(sections), 35)

    def test_section_4_maps_to_story(self):
        entry = next(row for row in FINAL_RULES if row[0] == "§4")
        self.assertEqual(entry[2], "check_story_structure")
        self.assertNotEqual(entry[2], "check_voice_config")

    def test_stage_one_checks_are_included(self):
        flags = {flag for _, _, flag in FINAL_RULES}
        self.assertTrue({
            "check_preproduction", "check_spelled_numbers", "check_word_count",
            "check_cta", "check_data_visualization", "check_youtube_seo",
        }.issubset(flags))
        self.assertIn("check_three_act_structure", flags)

    def test_no_deep_duplicate_section_labels(self):
        self.assertFalse(any("deep" in section.casefold()
                             for section, _, _ in FINAL_RULES))

    def test_voice_config_is_only_one_dispatch_key(self):
        source = (ROOT / "factory" / "validate.py").read_text(encoding="utf-8")
        self.assertEqual(source.count('"check_voice_config":'), 1)


class CapabilityWiringTests(unittest.TestCase):
    def test_provider_usage_tracking_is_wired(self):
        orchestrator = (ROOT / "factory" / "v13.py").read_text(encoding="utf-8")
        voice = (ROOT / "scripts" / "02b_generate_english_voice.py").read_text(
            encoding="utf-8")
        script = (ROOT / "scripts" / "01_generate_script.py").read_text(encoding="utf-8")
        downloader = (ROOT / "scripts" / "05b_multi_source_downloader.py").read_text(
            encoding="utf-8")
        self.assertIn('"SWC_COST_TRACKING"', orchestrator)
        for content in (voice, script, downloader):
            self.assertIn("log_api_call_from_env", content)

    def test_auto_recovery_is_called_from_stage_runner(self):
        source = (ROOT / "factory" / "v13.py").read_text(encoding="utf-8")
        self.assertIn("def _attempt_stage_recovery", source)
        self.assertIn("auto_recover(package, self.cfg)", source)
        self.assertIn("self._attempt_stage_recovery(name, validator)", source)

    def test_fallback_library_can_be_disabled(self):
        source = (ROOT / "scripts" / "01_generate_script.py").read_text(encoding="utf-8")
        self.assertIn('os.environ.get("SWC_FALLBACK_LIBRARY", "1").strip() != "0"', source)
        self.assertIn('"SWC_FALLBACK_LIBRARY"', (ROOT / "factory" / "v13.py").read_text(
            encoding="utf-8"))

    def test_recovery_failure_does_not_hide_original_stage_error(self):
        with tempfile.TemporaryDirectory() as temp:
            factory = self._factory(Path(temp))
            factory.cfg["capabilities"]["auto_recovery"] = True
            factory.folder = Path(temp) / "working" / "run"
            factory.folder.mkdir()
            package_path = factory.folder / "documentary_package.json"
            package_path.write_text("{}", encoding="utf-8")
            script = Path(temp) / "scripts" / "stage.py"
            script.write_text("pass\n", encoding="utf-8")
            original = StageFailed("script", "original stage failure", "repair stage")
            with patch("factory.v13.auto_recover", side_effect=RuntimeError("recovery failed")):
                with self.assertRaises(StageFailed) as caught:
                    factory._run_stage(
                        1, "script", ["stage.py"], [], lambda: [package_path],
                        lambda: (_ for _ in ()).throw(original),
                        validator=lambda: (False, ["still invalid"]),
                    )
            self.assertIs(caught.exception, original)
            log_text = next((Path(temp) / "logs").glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("Automatic recovery failed; preserving original stage error", log_text)
            self.assertIn("original stage failure", log_text)

    def test_successful_title_recovery_requires_valid_package(self):
        with tempfile.TemporaryDirectory() as temp:
            factory = self._factory(Path(temp))
            factory.cfg["capabilities"]["auto_recovery"] = True
            factory.folder = Path(temp) / "working" / "run"
            factory.folder.mkdir()
            package_path = factory.folder / "documentary_package.json"
            package_path.write_text(json.dumps({"titles": ["bad"]}), encoding="utf-8")

            def validator():
                package = json.loads(package_path.read_text(encoding="utf-8"))
                return package.get("titles") == [factory.topic], ["invalid title"]

            self.assertTrue(factory._attempt_stage_recovery("script", validator))
            recovered = json.loads(package_path.read_text(encoding="utf-8"))
            self.assertEqual(recovered["titles"], [factory.topic])
            self.assertTrue(recovered["auto_recovery"])

    @staticmethod
    def _factory(root):
        working = root / "working"
        scripts = root / "scripts"
        vault = root / "vault"
        music = vault / "music"
        for directory in (working, scripts, music, vault / "pixabay"):
            directory.mkdir(parents=True, exist_ok=True)
        config = yaml.safe_load(
            (ROOT / "tests" / "fixtures" / "sample_config.yaml").read_text(
                encoding="utf-8"))
        config["paths"].update(
            working_dir=str(working), scripts_dir=str(scripts), logs_dir=str(root / "logs"),
            metrics_dir=str(root / "metrics"), vault_dir=str(vault),
            env_file=str(root / ".env"))
        config["assets"].update(vault_path=str(vault / "pixabay"), music_dir=str(music))
        config_path = root / "config.yaml"
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return Factory(config_path)


class FolderStructureStageTests(unittest.TestCase):
    def _complete_folder(self, folder):
        for name in ("documentary_package.json", "clips_mapping.json", "voice_en.mp3",
                     "subtitles_en.srt", "subtitles_hi.srt"):
            (folder / name).write_text("fixture", encoding="utf-8")
        (folder / "graphics_output").mkdir()

    def test_stage_6_allows_missing_or_empty_thumbnails(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._complete_folder(folder)
            self.assertTrue(validate_folder_structure(folder, require_thumbnails=False)[0])
            (folder / "thumbnails").mkdir()
            self.assertTrue(validate_folder_structure(folder, require_thumbnails=False)[0])

    def test_stage_8_requires_nonempty_thumbnails(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            self._complete_folder(folder)
            (folder / "thumbnails").mkdir()
            self.assertFalse(validate_folder_structure(folder, require_thumbnails=True)[0])
            (folder / "thumbnails" / "thumbnail_v1.jpg").write_bytes(b"image")
            self.assertTrue(validate_folder_structure(folder, require_thumbnails=True)[0])

    def test_stage_6_does_not_create_thumbnails_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            factory = CapabilityWiringTests._factory(Path(temp))
            factory.folder = Path(temp) / "working" / "run"
            factory.folder.mkdir()
            factory.cfg["validation"]["check_folder_structure"] = True
            factory.cfg["music_set"] = "a"
            (factory.folder / "video_with_voice.mp4").write_bytes(b"video")
            factory._run_script = lambda *args, **kwargs: []
            factory._probe_duration = lambda *args, **kwargs: 1.0
            factory.stage_6()
            self.assertFalse((factory.folder / "thumbnails").exists())


class SoundDesignBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.video = self.folder / "video.mp4"
        self.package = {
            "shotlist": [
                {"section": section, "duration": duration}
                for section, duration in (
                    ("hook", 10), ("act1", 100), ("act2", 200),
                    ("act3", 300), ("climax", 20),
                )
            ]
        }
        (self.folder / "documentary_package.json").write_text(
            json.dumps(self.package), encoding="utf-8")
        self.cues = [
            {"type": "whoosh", "placement": "hook_to_act1", "duration": 1},
            {"type": "whoosh", "placement": "act2_to_act3", "duration": 1},
            {"type": "riser", "placement": "climax_start", "duration": 1},
            {"type": "impact", "placement": "climax_end", "duration": 1},
        ]

    def tearDown(self):
        self.temp.cleanup()

    def _audit(self, rendered_cues):
        (self.folder / "sound_design_cues.json").write_text(json.dumps({
            "renderer": "ffmpeg-lavfi",
            "configured_cues": self.cues,
            "rendered_cues": rendered_cues,
        }), encoding="utf-8")

    def _expected_cues(self):
        return [
            {**self.cues[0], "start": 10},
            {**self.cues[1], "start": 310},
            {**self.cues[2], "start": 608.9},
            {**self.cues[3], "start": 630.1},
        ]

    def test_act_boundaries_follow_shotlist_durations(self):
        boundaries = compute_act_boundaries(self.package, 630)
        self.assertAlmostEqual(boundaries["hook_end"], 10)
        self.assertAlmostEqual(boundaries["act1_end"], 110)
        self.assertAlmostEqual(boundaries["act2_end"], 310)
        self.assertAlmostEqual(boundaries["act3_end"], 610)
        self.assertAlmostEqual(boundaries["climax_start"], 610)
        self.assertAlmostEqual(boundaries["climax_end"], 630)

    def test_sound_design_accepts_actual_section_placements(self):
        self._audit(self._expected_cues())
        config = {"sound_design": {"cues": self.cues, "minimum_peak_db": -55}}
        with patch("factory.validate._probe_media_duration", return_value=630), \
                patch("factory.validate._ffmpeg_peak", return_value=-20):
            passed, errors = validate_sound_design(self.video, config)
        self.assertEqual((passed, errors), (True, []))

    def test_sound_design_rejects_hardcoded_transition_timestamps(self):
        cues = self._expected_cues()
        cues[0]["start"] = 150
        cues[1]["start"] = 390
        self._audit(cues)
        config = {"sound_design": {"cues": self.cues, "minimum_peak_db": -55}}
        with patch("factory.validate._probe_media_duration", return_value=630), \
                patch("factory.validate._ffmpeg_peak", return_value=-20):
            passed, errors = validate_sound_design(self.video, config)
        self.assertFalse(passed)
        self.assertTrue(any("boundary" in error for error in errors))

    def test_sound_design_uses_config_timestamps_without_section_data(self):
        (self.folder / "documentary_package.json").write_text(
            json.dumps({"shotlist": [{"section": "misc", "duration": 630}]}),
            encoding="utf-8")
        overrides = {
            "hook_to_act1": 11, "act2_to_act3": 311,
            "climax_start": 608, "climax_end": 629,
        }
        cues = [dict(cue) for cue in self.cues]
        for cue in cues:
            cue["start"] = overrides[cue["placement"]]
        self._audit(cues)
        config = {"assembly": {"sfx_timestamps": overrides},
                  "sound_design": {"cues": self.cues, "minimum_peak_db": -55}}
        with patch("factory.validate._probe_media_duration", return_value=630), \
                patch("factory.validate._ffmpeg_peak", return_value=-20):
            passed, errors = validate_sound_design(self.video, config)
        self.assertEqual((passed, errors), (True, []))


if __name__ == "__main__":
    unittest.main()
