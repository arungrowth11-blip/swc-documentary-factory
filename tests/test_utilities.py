"""Local fixture tests for SWC helper utilities; no network/API requests."""

import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import yaml

from factory.utilities import (
    advance_topic_queue,
    apply_quick_mode,
    apply_safe_fallback,
    auto_recover,
    doctor_checks,
    estimate_video_length,
    load_topic_queue,
    log_api_call_from_env,
    low_memory_settings,
    prepare_topic,
    track_api_call,
)
from factory.validate import validate_source_cards


class TopicPreparationTests(unittest.TestCase):
    def test_expands_short_topic(self):
        result = prepare_topic("Tax")
        self.assertEqual(result["topic"], "How does Tax work?")
        self.assertTrue(result["changed"])

    def test_suggests_variations_for_broad_topic(self):
        result = prepare_topic("The impact of policy changes on wealth inequality in America")
        self.assertEqual(len(result["suggestions"]), 3)
        self.assertFalse(result["changed"])
        already_question = prepare_topic("How Billionaires Use Debt to Never Pay Tax Forever Today")
        self.assertFalse(already_question["suggestions"][0].startswith("How How"))

    def test_rejects_empty_topic(self):
        with self.assertRaises(ValueError):
            prepare_topic(" ")


class SafeFallbackTests(unittest.TestCase):
    def test_source_placeholder_is_marked_and_does_not_claim_evidence(self):
        source = {}
        result = apply_safe_fallback("source_cards", source)
        card = result["shotlist"][0]
        self.assertTrue(card["release_blocking_placeholder"])
        self.assertIn("UNVERIFIED", card["source_card"]["claim"])
        self.assertFalse(validate_source_cards(result, 1)[0])
        self.assertNotIn("shotlist", source)

    def test_title_and_silence_fallbacks_are_auditable(self):
        title = apply_safe_fallback("title_thumbnail", {}, "How Tax Works")
        silence = apply_safe_fallback("climax_silence", {})
        self.assertEqual(title["titles"], ["How Tax Works"])
        self.assertTrue(silence["fallback_actions"])
        self.assertFalse(apply_safe_fallback("source_cards", {"shotlist": [
            {"graphic_type": "source_card"}]})["fallback_actions"])

    def test_unknown_fallback_fails_explicitly(self):
        with self.assertRaises(ValueError):
            apply_safe_fallback("unknown", {})


class VideoLengthTests(unittest.TestCase):
    def test_estimate_adds_pause_time(self):
        estimate = estimate_video_length("word " * 1400)
        self.assertEqual(estimate["word_count"], 1400)
        self.assertAlmostEqual(estimate["minutes"], 10.36, places=2)
        self.assertEqual(estimate["warnings"], [])

    def test_short_and_long_estimates_warn(self):
        self.assertTrue(estimate_video_length("word " * 800)["warnings"])
        self.assertTrue(estimate_video_length("word " * 3000)["warnings"])

    def test_invalid_inputs_reject(self):
        with self.assertRaises(ValueError):
            estimate_video_length("text", 10, 8)
        with self.assertRaises(TypeError):
            estimate_video_length(None)


class ApiTrackingTests(unittest.TestCase):
    def test_counts_calls_and_warns_at_eighty_percent(self):
        with tempfile.TemporaryDirectory() as temp:
            now = datetime(2026, 10, 20, 9)
            for _ in range(4):
                result = track_api_call("Groq", "completion", temp, {"groq": 5}, now)
            self.assertTrue(result["warning"])
            saved = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["days"]["2026-10-20"]["groq"]["calls"], 4)

    def test_rejects_bad_provider_and_metrics_file(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                track_api_call("", "endpoint", temp)
            path = Path(temp) / "api_usage_2026-10.json"
            path.write_text("{bad", encoding="utf-8")
            with self.assertRaises(ValueError):
                track_api_call("groq", "endpoint", temp, now=datetime(2026, 10, 20))

    def test_env_wrapper_tracks_only_when_configured(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(log_api_call_from_env("groq", "call")["tracked"])
        with tempfile.TemporaryDirectory() as temp, patch.dict(
                os.environ, {"SWC_METRICS_DIR": temp, "SWC_API_DAILY_LIMITS": '{"groq": 1}'}):
            result = log_api_call_from_env("groq", "call")
            self.assertTrue(result["tracked"])
            self.assertTrue(Path(result["path"]).is_file())


class AutoRecoveryTests(unittest.TestCase):
    def test_removes_bom_and_header_leak(self):
        self.assertEqual(auto_recover("\ufeffScript:\n\nThe story begins."), "The story begins.")

    def test_repairs_bad_title_without_mutating_input(self):
        source = {"titles": ["{shotlist corrupt}"]}
        fixed = auto_recover(source, {"video": {"topic": "How Tax Works"}})
        self.assertEqual(fixed["titles"], ["How Tax Works"])
        self.assertEqual(source["titles"], ["{shotlist corrupt}"])

    def test_rejects_unsupported_payload(self):
        with self.assertRaises(TypeError):
            auto_recover(7)


class TopicQueueTests(unittest.TestCase):
    def test_loads_and_advances_only_matching_topic(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "topics_queue.yaml"
            path.write_text(yaml.safe_dump({"next_index": 0, "topics": [
                {"topic": "How trusts work"}, {"topic": "Why rates differ"}]}), encoding="utf-8")
            self.assertEqual(load_topic_queue(path)["topics"][0]["topic"], "How trusts work")
            result = advance_topic_queue(path, "How trusts work")
            self.assertEqual(result["next_index"], 1)

    def test_queue_rejects_invalid_and_mismatched_advancement(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "topics_queue.yaml"
            path.write_text("topics: []\nnext_index: 0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                advance_topic_queue(path, "unexpected")
            path.write_text("topics: [null]\nnext_index: 0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_topic_queue(path)


class LowMemoryTests(unittest.TestCase):
    def test_caps_hardware_when_enabled(self):
        config = {"capabilities": {"low_memory_mode": True},
                  "hardware": {"cpu_threads": 8, "frame_cache_seconds": 90,
                               "max_parallel_downloads": 6}}
        settings = low_memory_settings(config)
        self.assertEqual(settings["cpu_threads"], 2)
        self.assertEqual(settings["frame_cache_seconds"], 30)

    def test_preserves_hardware_when_disabled(self):
        settings = low_memory_settings({"hardware": {"cpu_threads": 4}})
        self.assertFalse(settings["enabled"])
        self.assertEqual(settings["cpu_threads"], 4)


class DoctorTests(unittest.TestCase):
    def test_reports_local_paths_and_skips_network(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            work = root / "working"
            work.mkdir()
            env = root / ".env"
            env.write_text("fixture", encoding="utf-8")
            checks = doctor_checks({"paths": {"working_dir": str(work), "env_file": str(env)},
                                    "resource_guards": {"minimum_free_disk_gb": 0}})
            self.assertTrue(all(item["status"] != "fail" for item in checks))
            self.assertEqual(next(item for item in checks if item["check"] == "api_reachability")["status"],
                             "skipped")

    def test_detects_missing_required_module(self):
        checks = doctor_checks({}, ("module_that_does_not_exist_swc",))
        module_check = next(item for item in checks
                            if item["check"] == "module:module_that_does_not_exist_swc")
        self.assertEqual(module_check["status"], "fail")


class QuickModeTests(unittest.TestCase):
    def test_skips_only_expensive_optional_check(self):
        flags = {"check_color_consistency": True, "check_truth_rule": True,
                 "check_final_compliance": True}
        result = apply_quick_mode(flags, True)
        self.assertFalse(result["check_color_consistency"])
        self.assertTrue(result["check_truth_rule"])
        self.assertTrue(result["check_final_compliance"])

    def test_normal_mode_preserves_flags_and_rejects_bad_input(self):
        self.assertTrue(apply_quick_mode({"check_color_consistency": True}, False)[
            "check_color_consistency"])
        with self.assertRaises(TypeError):
            apply_quick_mode([], True)


if __name__ == "__main__":
    unittest.main()
