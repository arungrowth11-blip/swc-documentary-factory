"""Fixture-only acceptance and rejection tests for Phase 2 validators."""

import unittest
from unittest.mock import Mock, patch

from factory.validate import (
    validate_audio_mastering,
    validate_audio_mix,
    validate_data_visualization,
    validate_information_density,
    validate_preproduction,
    validate_source_tiers,
    validate_truth_ledger,
    validate_truth_rule,
    validate_visual_metaphors,
    validate_visual_storytelling,
    validate_youtube_seo,
)


LEDGER = [{"claim": "Claim", "source": "IRS", "date": "2021",
           "confidence": "HIGH", "type": "FACT", "source_tier": "1",
           "source_id": "SRC-1"}]
SEO = {
    "tags": [f"tag{i}" for i in range(15)],
    "hashtags": [f"#tag{i}" for i in range(5)],
    "chapters": [f"{i}:00 - Chapter {i}" for i in range(6)],
}

RULE_CASES = {
    "truth_rule": (
        validate_truth_rule,
        {"script_text": "The public record documents the strategy."},
        {"script_text": "I personally witnessed the secret meeting."},
        {"script_text": ""},
    ),
    "preproduction": (
        validate_preproduction,
        {"research": {"topic": "Wealth taxes", "target_audience": "Readers",
                      "central_question": "Why?", "central_contradiction": "Claim versus record",
                      "core_revelation": "The mechanism."}, "topic": "Wealth taxes", "audience": "Readers"},
        {"research": {}, "topic": "Wealth taxes", "audience": "Readers"},
        {"research": {}, "topic": "", "audience": ""},
    ),
    "source_tiers": (
        validate_source_tiers,
        {"ledger": LEDGER},
        {"ledger": [{**LEDGER[0], "source_tier": "4"}]},
        {"ledger": []},
    ),
    "truth_ledger": (
        validate_truth_ledger,
        {"ledger": LEDGER},
        {"ledger": [{**LEDGER[0], "date": "", "confidence": "maybe"}]},
        {"ledger": []},
    ),
    "information_density": (
        validate_information_density,
        {"shotlist": [{"duration": 60, "information_beat": "Fact one"},
                       {"duration": 60, "information_beat": "Fact two"}], "total_duration": 120},
        {"shotlist": [{"duration": 60, "information_beat": "Fact one"},
                       {"duration": 60}], "total_duration": 120},
        {"shotlist": [], "total_duration": 0},
    ),
    "visual_storytelling": (
        validate_visual_storytelling,
        {"shotlist": [{"shot_size": size} for size in ("establishing", "medium", "close", "macro")]},
        {"shotlist": [{"shot_size": "medium"}]},
        {"shotlist": []},
    ),
    "visual_metaphors": (
        validate_visual_metaphors,
        {"shotlist": [{"visual_metaphor": "image"}] * 4, "minimum_ratio": 0.75},
        {"shotlist": [{"visual_metaphor": "image"}] * 2 + [{}, {}], "minimum_ratio": 0.75},
        {"shotlist": [], "minimum_ratio": 0.75},
    ),
    "audio_mix": (
        validate_audio_mix,
        {"assembly": {"music_volume": 0.18, "music_target_db": -15}},
        {"assembly": {"music_volume": 0.5, "music_target_db": -15}},
        {"assembly": {"music_volume": 0}},
    ),
    "audio_mastering": (
        validate_audio_mastering,
        {"assembly": {"loudnorm_target": -16, "true_peak_target": -1.5}},
        {"assembly": {"loudnorm_target": -30, "true_peak_target": -0.5}},
        {"assembly": {}},
    ),
    "data_visualization": (
        validate_data_visualization,
        {"shotlist": [{"shot_id": "chart", "graphic_type": "bar_chart",
                       "data": [{"label": "Worker", "value": 30}, {"label": "Other", "value": 10}],
                       "unit": "percent", "data_source": "SRC-1"}], "ledger": LEDGER},
        {"shotlist": [{"graphic_type": "bar_chart", "data": [], "data_source": ""}], "ledger": LEDGER},
        {"shotlist": [], "ledger": LEDGER},
    ),
    "youtube_seo": (
        validate_youtube_seo,
        {"package": {"seo": SEO}},
        {"package": {"seo": {**SEO, "chapters": ["0:00 - Same"] * 6}}},
        {"package": {}},
    ),
}


def _make_acceptance_test(validator, valid_case):
    def test(self):
        self.assertTrue(validator(**valid_case)[0])
    return test


def _make_rejection_test(validator, invalid_case, edge_case):
    def test(self):
        for case in (invalid_case, edge_case):
            with self.subTest(case=case):
                self.assertFalse(validator(**case)[0])
    return test


class Phase2ComplianceTests(unittest.TestCase):
    def test_audio_mastering_checks_rendered_loudness_and_peak(self):
        assembly = {"loudnorm_target": -16, "true_peak_target": -1.5}
        results = [
            Mock(returncode=0, stderr='{"input_i":"-16.2","input_tp":"-1.6"}'),
            Mock(returncode=0, stderr='{"input_i":"-20.0","input_tp":"-0.5"}'),
        ]
        with patch("factory.validate.subprocess.run", side_effect=results):
            self.assertTrue(validate_audio_mastering(assembly, "fixture.mp4")[0])
            self.assertFalse(validate_audio_mastering(assembly, "fixture.mp4")[0])


for _name, (_validator, _valid, _invalid, _edge) in RULE_CASES.items():
    setattr(Phase2ComplianceTests, f"test_{_name}_accepts_valid", _make_acceptance_test(_validator, _valid))
    setattr(Phase2ComplianceTests, f"test_{_name}_rejects_invalid_and_edge", _make_rejection_test(_validator, _invalid, _edge))


if __name__ == "__main__":
    unittest.main()
