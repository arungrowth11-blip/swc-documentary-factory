"""Offline tests for the deeper editorial and production compliance gates."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory.validate import (
    generate_compliance_report,
    validate_absolute_silence,
    validate_chart_integrity,
    validate_claim_attribution,
    validate_color_consistency,
    validate_financial_context,
    validate_filler_density,
    validate_graphic_consistency,
    validate_insider_persona,
    validate_motion_variety,
    validate_music_arc,
    validate_open_loop_distribution,
    validate_shot_size_distribution,
    validate_sfx_placement,
    validate_subtitle_audio_sync,
    validate_typography_hierarchy,
)


class DeepComplianceTests(unittest.TestCase):
    def test_open_loops_are_act_distributed_and_rhetorical(self):
        good = {"script": {"acts": {
            "act1": "Why does the rule work?",
            "act2": "What changed the incentives?",
            "act3": "How does the evidence resolve it?",
        }}}
        clustered = {"script": {"acts": {
            "act1": "Why? What? How?",
            "act2": "The explanation continues.",
            "act3": "The conclusion follows.",
        }}}
        self.assertTrue(validate_open_loop_distribution("Why? What? How?", good)[0])
        self.assertFalse(validate_open_loop_distribution("Why? What? How?", clustered)[0])
        self.assertFalse(validate_open_loop_distribution("", {})[0])

    def test_filler_density_threshold_and_empty_edge(self):
        self.assertTrue(validate_filler_density("A clear account explains the evidence.")[0])
        self.assertFalse(validate_filler_density(
            "Basically, essentially, in other words, repeated filler dominates this short passage.")[0])
        self.assertFalse(validate_filler_density(" ")[0])

    @staticmethod
    def _balanced_shots():
        sizes = ["establishing"] * 2 + ["medium"] * 4 + ["close"] * 3 + ["macro"]
        sections = ["act1"] * 4 + ["act2"] * 3 + ["act3"] * 3
        return [{"shot_size": size, "section": section}
                for size, section in zip(sizes, sections)]

    def test_shot_size_distribution_balanced_and_monotonous(self):
        good = {"shotlist": self._balanced_shots()}
        bad = {"shotlist": [{"shot_size": "establishing", "section": "act1"}] * 10}
        self.assertTrue(validate_shot_size_distribution(good)[0])
        self.assertFalse(validate_shot_size_distribution(bad)[0])
        self.assertFalse(validate_shot_size_distribution({})[0])

    def test_music_arc_distinct_tracks_and_duration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tracks = [root / f"music_act{i}.mp3" for i in (1, 2, 3)]
            for index, path in enumerate(tracks):
                path.write_bytes(bytes([index + 1]) * 8)
            with patch("factory.validate._probe_media_duration", side_effect=[300, 400, 300]):
                self.assertTrue(validate_music_arc(root, 1000)[0])
            tracks[2].write_bytes(tracks[1].read_bytes())
            with patch("factory.validate._probe_media_duration", return_value=500):
                self.assertFalse(validate_music_arc(root, 1000)[0])
            self.assertFalse(validate_music_arc(root, 0)[0])

    def test_sfx_placement_around_silence(self):
        cues = [
            {"placement": "hook_to_act1", "start": 2, "duration": 0.5},
            {"placement": "act2_to_act3", "start": 5, "duration": 0.5},
            {"placement": "climax_start", "start": 8, "duration": 1},
            {"placement": "climax_end", "start": 12.1, "duration": 0.5},
        ]
        self.assertTrue(validate_sfx_placement(cues, 10, 12)[0])
        self.assertFalse(validate_sfx_placement(cues[:-1] + [
            {"placement": "climax_end", "start": 11, "duration": 1}], 10, 12)[0])
        self.assertFalse(validate_sfx_placement([], 10, 12)[0])

    def test_absolute_silence_requires_peak_below_floor(self):
        with patch("factory.validate._ffmpeg_peak", return_value=-55):
            self.assertTrue(validate_absolute_silence("fixture.mp4", 2, 4)[0])
        with patch("factory.validate._ffmpeg_peak", return_value=-20):
            self.assertFalse(validate_absolute_silence("fixture.mp4", 2, 4)[0])
        self.assertFalse(validate_absolute_silence("fixture.mp4", 4, 2)[0])

    def test_color_consistency_temperature_and_levels(self):
        with patch("factory.validate._sample_video_colors",
                   return_value=[(10, 10, 240)] * 24):
            self.assertTrue(validate_color_consistency("fixture.mp4")[0])
        with patch("factory.validate._sample_video_colors",
                   return_value=[(0, 4, 255), (60, 4, 255)] * 12):
            self.assertFalse(validate_color_consistency("fixture.mp4")[0])
        self.assertFalse(validate_color_consistency("fixture.mp4", 2)[0])

    def test_graphic_consistency_requires_hierarchy_and_single_pil(self):
        shot = {"source": "graphic", "renderer": "pil",
                "font_sizes": {"title": 64, "subtitle": 32, "body": 20},
                "gold_frame_percent": 12}
        self.assertTrue(validate_graphic_consistency({"shotlist": [shot]})[0])
        bad = {**shot, "renderer": "ai", "gold_frame_percent": 100}
        self.assertFalse(validate_graphic_consistency({"shotlist": [shot, bad]})[0])
        self.assertFalse(validate_graphic_consistency({"shotlist": []})[0])

    def test_chart_integrity_checks_labels_values_and_sources(self):
        ledger = [{"source_id": "SRC-1", "claim": "Claim"}]
        chart = {"graphic_type": "bar_chart", "data_source": "SRC-1",
                 "data": [{"label": "A", "value": 2}, {"label": "B", "value": 3}]}
        self.assertTrue(validate_chart_integrity(
            {"shotlist": [chart], "research": {"truth_ledger": ledger}})[0])
        bad = {**chart, "data_source": "", "data": [{"label": "", "value": "2"}]}
        self.assertFalse(validate_chart_integrity(
            {"shotlist": [bad], "research": {"truth_ledger": ledger}})[0])
        self.assertFalse(validate_chart_integrity({"shotlist": [], "research": {}})[0])

    def test_insider_persona_blocks_unsourced_first_person(self):
        self.assertTrue(validate_insider_persona("ProPublica reported the tax strategy.")[0])
        self.assertFalse(validate_insider_persona("I have seen billionaires avoid tax.")[0])
        self.assertFalse(validate_insider_persona("")[0])

    def test_financial_context_requires_units_and_tax_type(self):
        self.assertTrue(validate_financial_context(
            "The income tax rate was five percent of taxable income.")[0])
        self.assertFalse(validate_financial_context(
            "The tax rate was 5%. The company handled billions.")[0])
        self.assertFalse(validate_financial_context("")[0])

    def test_claim_attribution_dates_superlatives_and_absolutes(self):
        self.assertTrue(validate_claim_attribution(
            "Musk became the richest person in 2021, according to the ranking.")[0])
        self.assertFalse(validate_claim_attribution(
            "Musk is the richest. The system always works this way.")[0])
        self.assertFalse(validate_claim_attribution("")[0])

    def test_typography_hierarchy_and_long_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            srt = Path(temp) / "subtitles.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nReadable caption\n",
                           encoding="utf-8")
            cfg = {"typography": {"hierarchy": {"title": 60, "subtitle": 30, "body": 18}}}
            self.assertTrue(validate_typography_hierarchy(srt, cfg)[0])
            srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n" + "x" * 61,
                           encoding="utf-8")
            self.assertFalse(validate_typography_hierarchy(srt, cfg)[0])
            self.assertFalse(validate_typography_hierarchy(srt, {})[0])

    def test_subtitle_audio_sync_speed_and_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            srt = Path(temp) / "subtitles.srt"
            voice = Path(temp) / "voice.wav"
            srt.write_text("1\n00:00:00,000 --> 00:00:03,000\n" + "x" * 48 + "\n",
                           encoding="utf-8")
            with patch("factory.validate._probe_media_duration", return_value=3):
                self.assertTrue(validate_subtitle_audio_sync(srt, voice)[0])
            with patch("factory.validate._probe_media_duration", return_value=8):
                self.assertFalse(validate_subtitle_audio_sync(srt, voice)[0])
            self.assertFalse(validate_subtitle_audio_sync(srt, Path(temp) / "missing.wav")[0])

    def test_motion_variety_requires_gentle_moving_open(self):
        package = {"shotlist": [
            {"camera_movement": "slow push in"},
            {"camera_movement": "gentle pan left"},
        ]}
        self.assertTrue(validate_motion_variety(package)[0])
        self.assertFalse(validate_motion_variety({"shotlist": [
            {"camera_movement": "static"}, {"camera_movement": "static"}]})[0])
        self.assertFalse(validate_motion_variety({})[0])

    def test_compliance_report_has_scores_remediation_and_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "video.mp4"
            base = {"overall_status": "warn", "score_percent": 75, "rules_checked": 2,
                    "matrix": [{"rule": "§1", "category": "Story", "status": "pass", "issues": []},
                               {"rule": "§2", "category": "Legal", "status": "warn",
                                "issues": ["Add a date"]}]}
            def fake_final(package, path, config):
                (Path(path).parent / "compliance_final.json").write_text(
                    json.dumps(base), encoding="utf-8")
                return True, []
            with patch("factory.validate.validate_final_compliance", side_effect=fake_final):
                self.assertTrue(generate_compliance_report({}, video, {})[0])
            report = json.loads((Path(temp) / "compliance_report.json").read_text(encoding="utf-8"))
            summary = (Path(temp) / "compliance_summary.md").read_text(encoding="utf-8")
            self.assertEqual(report["category_scores"], {"Story": 100.0, "Legal": 0.0})
            self.assertEqual(report["matrix"][1]["remediation"], "Add a date")
            self.assertIn("75.0%", summary)

    def test_compliance_report_reports_missing_matrix(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch("factory.validate.validate_final_compliance", return_value=(False, ["failed"])):
                self.assertFalse(generate_compliance_report({}, Path(temp) / "video.mp4", {})[0])


if __name__ == "__main__":
    unittest.main()
