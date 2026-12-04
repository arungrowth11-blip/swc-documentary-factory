"""Integration regressions for the Video #3 production blockers."""

import json
import tempfile
import unittest
from pathlib import Path

from factory.asset_matching import missing_media_shot_ids
from factory.cache import cached_provider_text
from factory.package_helpers import build_source_card_shot
from factory.validate import (
    resolve_sfx_timeline,
    validate_final_compliance,
    validate_graphic_consistency,
    validate_source_cards,
)


ROOT = Path(__file__).resolve().parent.parent


def _is_json_object(text):
    try:
        return isinstance(json.loads(text), dict)
    except (TypeError, ValueError):
        return False


class TestPhase5Integration(unittest.TestCase):
    def test_sfx_resolution_no_keyerror_with_real_config(self):
        """P0-2: Real config cues resolve to startable timeline entries."""
        import yaml

        config = yaml.safe_load(
            (ROOT / "factory" / "config.yaml").read_text(encoding="utf-8")
        )
        cues = config.get("sound_design", {}).get("cues", [])
        resolved = resolve_sfx_timeline(cues, silence_start=400, silence_end=402)
        self.assertTrue(resolved)
        for cue in resolved:
            if isinstance(cue, dict):
                self.assertIn("start", cue, f"Cue {cue.get('placement')} missing 'start' key")

    def test_no_buy_borrow_die_in_script_generator(self):
        """P0-3: The script generator must not embed the former video topic."""
        text = (ROOT / "scripts" / "01_generate_script.py").read_text(encoding="utf-8")
        forbidden = (
            "BUY BORROW DIE",
            "Buy Borrow Die",
            "BuyBorrowDie",
            "STEP 1: BUY",
            "STEP 2: BORROW",
            "STEP 3: DIE",
            "step-up basis wipes capital gains",
        )
        lowered = text.casefold()
        for phrase in forbidden:
            self.assertNotIn(phrase.casefold(), lowered, f"Hardcoded topic string found: {phrase}")

    def test_hard_gate_blocks_real_media_failure_above_minimum_score(self):
        """P0-1: Four real media failures hard-fail an otherwise passing matrix."""
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            ledger_entry = {
                "source_id": "SRC-0001",
                "claim": "A documented finding",
                "source": "Public report",
                "date": "2024",
                "source_tier": "1",
            }
            script_text = " ".join(["evidence?"] * 1397 + ["like", "subscribe", "support"])
            package = {
                "titles": ["Evidence Report"],
                "thumbnail": {"text_overlay": "Evidence"},
                "research": {"truth_ledger": [ledger_entry]},
                "script": {"full_text": script_text},
                "seo": {
                    "tags": [f"tag-{index}" for index in range(15)],
                    "hashtags": [f"#tag{index}" for index in range(5)],
                    "chapters": [
                        "0:00 - Start",
                        "1:00 - Research",
                        "2:00 - Evidence",
                        "3:00 - Findings",
                        "4:00 - Context",
                        "5:00 - Conclusion",
                    ],
                },
                "shotlist": [
                    {"shot_id": "01", "section": "act1", "graphic_type": "none"},
                    {"shot_id": "02", "section": "act2", "graphic_type": "none"},
                    {
                        "shot_id": "03_MissingGraphic",
                        "section": "act3",
                        "graphic_type": "chart",
                        "source": "graphic",
                        "graphic_description": "Evidence chart",
                        "renderer": "pil",
                    },
                    build_source_card_shot("04_SourceCard", ledger_entry),
                    {"shot_id": "05_CTA", "section": "cta", "graphic_type": "none"},
                    {"shot_id": "06_CTA", "section": "cta", "graphic_type": "none"},
                    {"shot_id": "07_CTA", "section": "cta", "graphic_type": "none"},
                ],
            }
            config = {
                "system_16_compliance": {
                    "word_count_min": 1400,
                    "word_count_max": 1650,
                    "min_source_cards": 1,
                },
                "voice": {
                    "gender": "male",
                    "age": "mature",
                    "tone": "calm, controlled, deep",
                    "name": "en-US-ChristopherNeural",
                },
                "validation": {
                    "check_story_structure": True,
                    "check_three_act_structure": True,
                    "check_open_loops": True,
                    "check_voice_config": True,
                    "check_spelled_numbers": True,
                    "check_word_count": True,
                    "check_source_cards": True,
                    "check_title_thumbnail_match": True,
                    "check_cta": True,
                    "check_youtube_seo": True,
                    "check_audio_mix_real": True,
                    "check_color_grade_real": True,
                    "check_graphics_files_real": True,
                    "check_copyright_real": True,
                    "final_compliance_pass_percent": 80,
                    "final_compliance_min_percent": 40,
                }
            }
            passed, errors = validate_final_compliance(
                package, output / "video.mp4", config
            )
            report = json.loads(
                (output / "compliance_final.json").read_text(encoding="utf-8")
            )
            self.assertGreater(report["score_percent"], 60.0)
            self.assertEqual(report["overall_status"], "fail")
            self.assertFalse(passed)
            self.assertEqual(
                {row["rule"] for row in report["matrix"] if row["status"] == "fail"},
                {"§42", "§47", "§48", "§51"},
            )
            self.assertTrue(all(f"§{section}" in " ".join(errors)
                                for section in ("42", "47", "48", "51")))

    def test_05e_skips_graphic_shots_and_avoids_prefix_collisions(self):
        """P0-6: Missing-media repair selects only genuinely missing stock shots."""
        shot_lookup = {
            "10_stock": {"shot_id": "10_stock", "source": "pixabay"},
            "20_card": {
                "shot_id": "20_card",
                "source": "graphic",
                "graphic_type": "source_card",
            },
            "30_clip": {"shot_id": "30_clip", "source": "pexels"},
        }
        available_files = [
            Path("100_stock.mp4"),
            Path("30_clip.mp4"),
        ]
        self.assertEqual(missing_media_shot_ids(shot_lookup, available_files), ["10_stock"])

    def test_cache_does_not_reuse_invalid_json_response(self):
        """P0-5: Rejected provider responses are not persisted for retry."""
        with tempfile.TemporaryDirectory() as temporary:
            responses = iter(["not-json", '{"ok": true}'])
            calls = []

            def provider():
                calls.append(True)
                return next(responses)

            first = cached_provider_text(
                "test-provider", "model", "system", "prompt", provider,
                cache_dir=temporary, validator=_is_json_object,
            )
            second = cached_provider_text(
                "test-provider", "model", "system", "prompt", provider,
                cache_dir=temporary, validator=_is_json_object,
            )
            self.assertEqual(first, "not-json")
            self.assertEqual(second, '{"ok": true}')
            self.assertEqual(len(calls), 2)

    def test_source_cards_include_complete_graphic_schema(self):
        """P0-4: Source-card construction emits schema accepted by real validators."""
        ledger_entry = {
            "source_id": "SRC-0001",
            "claim": "A documented finding",
            "source": "Public report",
            "date": "2024",
            "source_tier": "1",
        }
        card = build_source_card_shot("01_Source_Card_SRC-0001", ledger_entry)
        self.assertEqual(card["renderer"], "pil")
        self.assertEqual(card["font_sizes"], {"title": 64, "subtitle": 32, "body": 20})
        self.assertEqual(card["gold_frame_percent"], 12)
        package = {
            "research": {"truth_ledger": [ledger_entry]},
            "shotlist": [card],
        }
        self.assertTrue(validate_source_cards(package)[0])
        self.assertTrue(validate_graphic_consistency(package)[0])


if __name__ == "__main__":
    unittest.main()
