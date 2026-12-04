"""Offline regressions for the Video #3 startup blockers."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from factory.cache import cached_provider_text
from factory.errors import StageFailed
from factory.v13 import Factory
from factory.validate import (
    resolve_sfx_timeline,
    validate_claim_attribution,
    validate_final_compliance,
    validate_financial_context,
    validate_financial_terms,
    validate_spelled_numbers,
    validate_subtitle_style,
)


ROOT = Path(__file__).resolve().parent


class FreshTopicStageTests(unittest.TestCase):
    def make_factory(self, root, dry_run=False):
        config = yaml.safe_load(
            (ROOT / "fixtures" / "sample_config.yaml").read_text(encoding="utf-8")
        )
        working, scripts, vault = (root / name for name in ("working", "scripts", "vault"))
        music, media = vault / "music", vault / "pixabay"
        for directory in (working, scripts, music, media):
            directory.mkdir(parents=True, exist_ok=True)
        config["video"].update(topic="A New Video Topic", topic_slug="NewVideo")
        config["paths"].update(
            working_dir=str(working), scripts_dir=str(scripts),
            vault_dir=str(vault), logs_dir=str(root / "logs"),
            metrics_dir=str(root / "metrics"), cache_dir=str(root / "cache"),
            env_file=str(root / ".env"), topic_queue=str(root / "queue.yaml"),
        )
        config["assets"].update(vault_path=str(media), music_dir=str(music))
        config_path = root / "config.yaml"
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return Factory(config_path, dry_run=dry_run)

    def test_new_topic_stage_methods_defer_paths_until_package_exists(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory = self.make_factory(Path(temporary))
            self.assertIsNone(factory.folder)
            methods = factory.stage_methods()
            self.assertEqual(methods[1][1](), [])
            self.assertEqual(methods[4][0][1], "05e_fix_missing_universal.py")
            self.assertEqual(methods[6][0][0], "07c_assemble_universal.py")

    def test_fresh_topic_dry_run_does_not_crash(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory = self.make_factory(Path(temporary), dry_run=True)
            self.assertTrue(factory.run())
            self.assertIsNone(factory.folder)

    def test_stage_one_skips_marker_until_action_creates_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory = self.make_factory(Path(temporary))
            package_dir = factory.working / "NewVideo"
            package_file = package_dir / "documentary_package.json"

            def action():
                package_dir.mkdir()
                package_file.write_text("{}", encoding="utf-8")
                factory.folder = package_dir
                return [package_file]

            factory._run_stage(
                1, "script", [], lambda: [], lambda: [package_file], action)
            self.assertTrue((package_dir / ".stage_complete_script.json").is_file())

    def test_stage_without_package_fails_before_marker_or_output_resolution(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory = self.make_factory(Path(temporary))
            with self.assertRaises(StageFailed):
                factory._run_stage(
                    1, "script", [], lambda: [], lambda: [factory.folder / "package.json"],
                    lambda: [])


class NumericValidationTests(unittest.TestCase):
    def test_spelled_year_passes_number_and_claim_checks(self):
        text = "In twenty twenty one, Musk paid zero tax."
        self.assertTrue(validate_spelled_numbers(text)[0])
        self.assertTrue(validate_claim_attribution(text)[0])
        self.assertTrue(validate_claim_attribution(
            "Musk currently paid zero tax in twenty twenty one.")[0])

    def test_current_claim_requires_year_or_attribution(self):
        self.assertFalse(validate_claim_attribution("Musk currently pays zero tax.")[0])
        self.assertTrue(validate_claim_attribution(
            "Musk currently pays zero tax, according to the report.")[0])

    def test_resolve_sfx_timeline_assigns_start_times_for_transition_cues(self):
        timeline = [
            {"type": "whoosh", "placement": "hook_to_act1", "duration": 1.2},
            {"type": "whoosh", "placement": "act2_to_act3", "duration": 1.0},
            {"type": "riser", "placement": "climax_start", "duration": 2.0},
        ]
        resolved = resolve_sfx_timeline(timeline, 120.0, 123.0)
        self.assertEqual(resolved[0]["start"], 0.0)
        self.assertEqual(resolved[1]["start"], 0.0)
        self.assertEqual(resolved[2]["start"], 117.9)

    def test_invalid_cached_llm_response_is_not_reused_on_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            calls = []

            def provider():
                calls.append("called")
                return '{"bad": true}'

            self.assertEqual(
                cached_provider_text(
                    "test-provider",
                    "model-a",
                    "system",
                    "prompt",
                    provider,
                    cache_dir=temporary,
                    validator=lambda text: False,
                ),
                '{"bad": true}',
            )
            self.assertEqual(
                cached_provider_text(
                    "test-provider",
                    "model-a",
                    "system",
                    "prompt",
                    provider,
                    cache_dir=temporary,
                    validator=lambda text: False,
                ),
                '{"bad": true}',
            )
            self.assertEqual(calls, ["called", "called"])

    def test_final_compliance_blocks_hard_media_failures_even_when_score_is_above_minimum(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {"validation": {
                "check_truth_rule": True,
                "check_sound_design": True,
                "check_graphic_palette": True,
                "final_compliance_pass_percent": 80,
                "final_compliance_min_percent": 60,
            }}
            path = Path(temporary) / "video.mp4"
            def fake_final_rule_result(flag, package, video_path, cfg, log=None):
                if flag == "check_graphic_palette":
                    return False, ["graphics missing"]
                return True, []

            with patch("factory.validate._final_rule_result", side_effect=fake_final_rule_result):
                valid, issues = validate_final_compliance({}, path, config)
            self.assertFalse(valid)
            self.assertTrue(any("graphics missing" in issue for issue in issues))

    def test_digit_and_spelled_currency_cases(self):
        self.assertFalse(validate_spelled_numbers("He paid 0 dollars.")[0])
        self.assertTrue(validate_spelled_numbers("The amount was $1.2 billion.")[0])

    def test_financial_terms_detect_spelled_amount_confusion(self):
        self.assertTrue(validate_financial_terms("Revenue reached ten billion dollars.")[0])
        self.assertFalse(validate_financial_terms(
            "The company profited ten billion dollars in revenue.")[0])

    def test_financial_context_detects_spelled_percentages(self):
        self.assertTrue(validate_financial_context(
            "The income tax rate was five percent of taxable income.")[0])
        self.assertFalse(validate_financial_context("The tax rate was five percent.")[0])


class SubtitleUnicodeTests(unittest.TestCase):
    @staticmethod
    def write_srt(path, body):
        path.write_text(
            f"1\n00:00:00,000 --> 00:00:02,000\n{body}\n",
            encoding="utf-8",
        )

    def test_devanagari_word_is_counted_as_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "hindi.srt"
            self.write_srt(path, "बिलियनेयर")
            self.assertTrue(validate_subtitle_style(path)[0])

    def test_one_word_cue_passes_and_oversized_cue_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "captions.srt"
            self.write_srt(path, "ZERO.")
            self.assertTrue(validate_subtitle_style(path)[0])
            self.write_srt(path, " ".join(["word"] * 30))
            self.assertFalse(validate_subtitle_style(path)[0])

    def test_english_subtitle_remains_valid(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "english.srt"
            self.write_srt(path, "The evidence changes the story.")
            self.assertTrue(validate_subtitle_style(path)[0])


if __name__ == "__main__":
    unittest.main()
