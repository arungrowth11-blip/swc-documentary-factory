"""Fixture-only acceptance and rejection tests for Phase 1 validators."""

import unittest
from unittest.mock import patch, Mock

from factory.validate import (
    climax_silence_window,
    validate_climax_silence,
    validate_color_grade,
    validate_cta,
    validate_open_loops,
    validate_rendered_climax_silence,
    validate_source_cards,
    validate_spelled_numbers,
    validate_three_act_structure,
    validate_title_thumbnail_match,
    validate_visual_contrast,
    validate_word_count,
)


def package(shots=None, text=""):
    return {"shotlist": shots or [], "script": {"full_text": text}}


RULE_CASES = {
    "three_act_structure": (
        validate_three_act_structure,
        {"package": package([{"section": f"act{i}"} for i in (1, 2, 3)])},
        {"package": package([{"section": "act2"}, {"section": "act1"}])},
        {"package": {}},
    ),
    "open_loops": (
        validate_open_loops,
        {"script_text": "Why? " + "x " * 20 + "What? " + "x " * 20 + "How?", "minimum": 3},
        {"script_text": "Only one?", "minimum": 3},
        {"script_text": "", "minimum": 1},
    ),
    "visual_contrast": (
        validate_visual_contrast,
        {"package": package([{"visual_metaphor": "worker beside billionaire"}])},
        {"package": package([{"visual_metaphor": "a city at night"}])},
        {"package": {}},
    ),
    "climax_silence": (
        validate_climax_silence,
        {"shotlist": [{"section": "act1", "duration": 4}, {"section": "climax", "duration": 4}], "total_duration": 16},
        {"shotlist": [{"section": "act1", "duration": 8}], "total_duration": 16},
        {"shotlist": [], "total_duration": 0},
    ),
    "spelled_numbers": (
        validate_spelled_numbers,
        {"script_text": "One hundred dollars, spoken in words."},
        {"script_text": "It cost 100 dollars."},
        {"script_text": ""},
    ),
    "word_count": (
        validate_word_count,
        {"script_text": "word " * 5, "minimum": 5, "maximum": 6},
        {"script_text": "word " * 4, "minimum": 5, "maximum": 6},
        {"script_text": "word " * 7, "minimum": 5, "maximum": 6},
    ),
    "color_grade": (
        validate_color_grade,
        {"assembly": {"color_grade": {"contrast": 1.2, "saturation": 1.05, "brightness": -0.03}}},
        {"assembly": {"color_grade": {"contrast": 1.0, "saturation": 1.05, "brightness": 0}}},
        {"assembly": {}},
    ),
    "source_cards": (
        validate_source_cards,
        {"package": package([{"graphic_type": "source_card", "source_card": {
            "source_id": "SRC-1", "claim": "A claim", "source": "IRS", "date": "2021",
            "source_tier": "1"}}]) | {"research": {"truth_ledger": [{"source_id": "SRC-1"}]}}},
        {"package": package([]), "minimum": 1},
        {"package": package([{"graphic_type": "source_card", "source_card": {"source_id": "missing"}}]) | {"research": {"truth_ledger": []}}},
    ),
    "title_thumbnail_match": (
        validate_title_thumbnail_match,
        {"package": {"titles": ["Why Billionaires Pay Less Tax"], "thumbnail": {"text_overlay": "Billionaire tax"}}},
        {"package": {"titles": ["A story about money"], "thumbnail": {"text_overlay": "Tax loophole"}}},
        {"package": {}},
    ),
    "cta": (
        validate_cta,
        {"package": package([{"section": "cta"}] * 3), "script_text": "Ending: subscribe, like, and support."},
        {"package": package([]), "script_text": "No call to action."},
        {"package": {}, "script_text": ""},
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


class Phase1ComplianceTests(unittest.TestCase):
    pass


class RenderedClimaxSilenceTests(unittest.TestCase):
    def test_silence_after_places_the_window_at_the_end_of_the_climax(self):
        shots = [
            {"section": "act3", "duration": 6},
            {"section": "climax", "duration": 6, "silence_after": 2.0},
            {"section": "cta", "duration": 6},
        ]

        self.assertEqual(climax_silence_window(shots, 180), (118.0, 120.0))

    def test_checks_silent_and_audible_rendered_climax(self):
        shots = [{"section": "climax", "duration": 4, "silence_after": 2.0}]
        outputs = [Mock(returncode=0, stdout="", stderr=f"max_volume: {value} dB")
                   for value in ("-inf", "-20.0")]
        with patch("factory.validate.subprocess.run", side_effect=outputs):
            self.assertTrue(validate_rendered_climax_silence("fixture.mp4", shots, 4)[0])
            self.assertFalse(validate_rendered_climax_silence("fixture.mp4", shots, 4)[0])


for _name, (_validator, _valid, _invalid, _edge) in RULE_CASES.items():
    setattr(Phase1ComplianceTests, f"test_{_name}_accepts_valid", _make_acceptance_test(_validator, _valid))
    setattr(Phase1ComplianceTests, f"test_{_name}_rejects_invalid_and_edge", _make_rejection_test(_validator, _invalid, _edge))


if __name__ == "__main__":
    unittest.main()
