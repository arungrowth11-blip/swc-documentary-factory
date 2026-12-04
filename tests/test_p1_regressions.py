"""Offline regression tests for the Phase 2 reliability fixes."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from factory.v13 import Factory, STAGES
from factory.errors import ValidationFailed
from factory.validate import (
    _resolved_music_directory,
    validate_copyright_safety,
    validate_final_compliance,
    validate_insider_persona,
    validate_music_arc,
)

TESTS = Path(__file__).resolve().parent


class P1RegressionTests(unittest.TestCase):
    def make_factory(self, root, topic="The Step-Up Basis Loophole", slug="StepUpBasis"):
        working, scripts, vault = (root / name for name in ("working", "scripts", "vault"))
        music, pixabay = vault / "music", vault / "pixabay"
        for directory in (working, scripts, music, pixabay):
            directory.mkdir(parents=True, exist_ok=True)
        config = yaml.safe_load((TESTS / "fixtures" / "sample_config.yaml").read_text(
            encoding="utf-8"))
        config["video"].update(topic=topic, topic_slug=slug)
        config["paths"].update(
            working_dir=str(working), scripts_dir=str(scripts), logs_dir=str(root / "logs"),
            metrics_dir=str(root / "metrics"), vault_dir=str(vault),
            topic_queue=str(root / "queue.yaml"), env_file=str(root / ".env"))
        config["assets"].update(vault_path=str(pixabay), music_dir=str(music))
        config_path = root / "config.yaml"
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return Factory(config_path), config

    def test_final_compliance_passes_at_target_threshold(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {"validation": {"check_truth_rule": True}}
            with patch("factory.validate._final_rule_result", return_value=(True, [])):
                valid, issues = validate_final_compliance({}, Path(temporary) / "video.mp4", config)
            self.assertTrue(valid)
            self.assertEqual(issues, [])

    def test_missing_thumbnail_sections_are_advisory_warnings(self):
        with tempfile.TemporaryDirectory() as temporary:
            video_path = Path(temporary) / "video.mp4"
            config = {"validation": {
                "check_thumbnail_variants": True,
                "check_title_thumbnail_match": True,
                "final_compliance_pass_percent": 100,
                "final_compliance_min_percent": 90,
            }}
            with patch(
                "factory.validate._final_rule_result",
                return_value=(False, ["thumbnail issue"]),
            ) as check_rule:
                valid, warnings = validate_final_compliance({}, video_path, config)

            report = json.loads((Path(temporary) / "compliance_final.json").read_text())
            statuses = {row["rule"]: row["status"] for row in report["matrix"]}
            self.assertTrue(valid, warnings)
            self.assertEqual(len(statuses), 2)
            self.assertEqual(set(statuses.values()), {"warn"})
            self.assertEqual(check_rule.call_count, 0)
            self.assertEqual(report["score_percent"], 100)

    def test_warning_threshold_keeps_failed_matrix_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {"validation": {"check_truth_rule": True, "check_attribution": True,
                                     "final_compliance_pass_percent": 80,
                                     "final_compliance_min_percent": 50}}
            with patch("factory.validate._final_rule_result",
                       side_effect=[(True, []), (False, ["needs attribution"])]):
                valid, issues = validate_final_compliance({}, Path(temporary) / "video.mp4", config)
            report = json.loads((Path(temporary) / "compliance_final.json").read_text())
            self.assertTrue(valid)
            self.assertTrue(issues)
            self.assertEqual(report["overall_status"], "warn")
            self.assertEqual(report["matrix"][1]["status"], "fail")

    def test_below_minimum_threshold_fails_with_rule_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {"validation": {"check_truth_rule": True, "check_attribution": True,
                                     "final_compliance_min_percent": 60}}
            with patch("factory.validate._final_rule_result",
                       side_effect=[(True, []), (False, ["needs attribution"])]):
                valid, issues = validate_final_compliance({}, Path(temporary) / "video.mp4", config)
            self.assertFalse(valid)
            self.assertIn("needs attribution", " ".join(issues))

    def test_subprocess_timeout_is_written_as_a_failed_rule(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {"validation": {"check_truth_rule": True}}
            timeout = subprocess.TimeoutExpired("ffprobe", 30)
            with patch("factory.validate._final_rule_result", side_effect=timeout):
                valid, issues = validate_final_compliance({}, Path(temporary) / "video.mp4", config)
            report = json.loads((Path(temporary) / "compliance_final.json").read_text())
            self.assertFalse(valid)
            self.assertIn("timed out", issues[0])
            self.assertEqual(report["matrix"][0]["status"], "fail")

    def test_inclusive_we_our_voice_passes_but_singular_claim_fails(self):
        self.assertTrue(validate_insider_persona("We can see our tax system at work.")[0])
        self.assertFalse(validate_insider_persona("I know billionaires avoid tax.")[0])

    def test_music_directory_uses_config_or_auto_selection_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            config = {"assets": {"music_dir": str(folder)}}
            for music_set in ("a", "b", "c", "d"):
                config["music_set"] = music_set
                self.assertEqual(
                    _resolved_music_directory(config, folder),
                    folder / f"set_{music_set}",
                )
            (folder / "selected_music_set.json").write_text('{"set":"d"}', encoding="utf-8")
            config["music_set"] = "auto"
            self.assertEqual(_resolved_music_directory(config, folder), folder / "set_d")

    def test_auto_music_selection_uses_topic_hash_and_available_sets(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            music_root = Path(factory.cfg["assets"]["music_dir"])
            for music_set in ("c", "d"):
                (music_root / f"set_{music_set}").mkdir()

            topic_slug = "rotation-topic"
            factory.slug = topic_slug
            factory.cfg["music_set"] = "auto"
            with patch.dict(os.environ, {"SWC_TOPIC_SLUG": topic_slug}):
                selected = factory._selected_music_set()

            topic_hash = int(hashlib.md5(topic_slug.encode("utf-8")).hexdigest()[:8], 16)
            self.assertEqual(selected, ("c", "d")[topic_hash % 2])
            factory.cfg["music_set"] = "D"
            factory._validate_paths()
            self.assertEqual(factory._selected_music_set(), "d")

    def test_music_advisory_accepts_sets_c_and_d(self):
        with tempfile.TemporaryDirectory() as temporary:
            for music_set in ("c", "d", "C", "D"):
                config = {
                    "music_set": music_set,
                    "assets": {"music_dir": temporary},
                }
                self.assertEqual(
                    validate_copyright_safety(
                        {"shotlist": [{"source": "pixabay"}]}, config
                    ),
                    (True, []),
                )

    def test_music_arc_discovers_sets_c_and_d(self):
        for music_set in ("c", "d"):
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                music_dir = root / f"set_{music_set}"
                music_dir.mkdir()
                for index in (1, 2, 3):
                    (music_dir / f"music_act{index}.mp3").write_bytes(bytes([index]))
                with patch("factory.validate._probe_media_duration", return_value=100):
                    self.assertEqual(validate_music_arc(root, 100), (True, []))

    def test_auto_music_selection_without_marker_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError, "marker is missing"):
                _resolved_music_directory(
                    {"music_set": "auto", "assets": {"music_dir": temporary}}, temporary)

    def test_graphics_validation_fails_if_package_is_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            (factory.folder / "graphics_output").mkdir(parents=True)
            (factory.folder / "graphics_output" / "graphic.mp4").write_bytes(b"graphic")
            valid, issues = factory.validate_graphics()
            self.assertFalse(valid)
            self.assertIn("Package missing", issues[0])

    def test_graphics_validation_accepts_visualkit_for_required_graphics(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            graphics_dir = factory.folder / "graphics_output"
            graphics_dir.mkdir(parents=True)
            (graphics_dir / "placeholder.png").write_bytes(b"graphic")
            package = {
                "shotlist": [{
                    "shot_id": "source_card_01",
                    "source": "graphic",
                    "graphic_type": "source_card",
                    "graphic_description": "Source card for a verified claim",
                    "renderer": "pil",
                }]
            }
            package_path = factory.folder / "documentary_package.json"
            package_path.write_text(json.dumps(package), encoding="utf-8")
            visualkit_dir = factory.folder / "visualkit_output"
            visualkit_dir.mkdir()
            (visualkit_dir / "visual_001_vk.mp4").write_bytes(b"video")

            self.assertEqual(factory.validate_graphics(), (True, []))

    def test_stage_seven_thumbnails_precede_stage_eight_review(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            factory.cfg["validation"]["check_final_compliance"] = True
            factory.cfg["features"]["generate_shorts"] = False
            stage7 = factory.stage_methods()[7]
            stage8 = factory.stage_methods()[8]
            thumbnail_outputs = stage7[2]()
            review_outputs = stage8[2]()
            self.assertEqual(stage7[0], ["16c_quick_thumbnail.py"])
            self.assertIn(factory.folder / "thumbnails", thumbnail_outputs)
            self.assertIn(factory.folder / "compliance_report.json", thumbnail_outputs)
            self.assertEqual(stage8[0], ["14_director_review.py"])
            self.assertIn(factory.folder / "director_review_full.json", review_outputs)
            self.assertNotIn(factory.folder / "compliance_report.json",
                             factory.stage_methods()[9][2]())

    def test_from_stage_seven_dispatches_thumbnail_stage(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            factory.cfg["features"]["generate_shorts"] = False
            calls = []

            with patch.object(factory, "find_folder", return_value=factory.folder), \
                    patch.object(factory, "_check_resources"), \
                    patch.object(
                        factory, "_run_stage",
                        side_effect=lambda number, name, scripts, *args:
                            calls.append((number, name, scripts)),
                    ), \
                    patch.object(factory, "_clean_old_temporary_files"):
                self.assertTrue(factory.run(only_stage=7))

            self.assertEqual(calls, [(7, "thumbnail", ["16c_quick_thumbnail.py"])])

    def test_stage_ten_upload_is_optional_and_does_not_change_stages_one_to_nine(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            factory.cfg["features"].pop("upload_youtube", None)
            calls = []

            with patch.dict(os.environ):
                os.environ.pop("SWC_UPLOAD_YOUTUBE", None)
                with patch.object(factory, "find_folder", return_value=factory.folder), \
                        patch.object(factory, "_check_resources"), \
                        patch.object(
                            factory, "_run_stage",
                            side_effect=lambda *args: calls.append(args),
                        ), \
                        patch.object(factory, "_clean_old_temporary_files"):
                    self.assertTrue(factory.run(only_stage=10))

            self.assertEqual(len(STAGES), 9)
            self.assertEqual(factory.stage_methods()[10][0], ["13b_youtube_upload.py"])
            self.assertEqual(calls, [])

    def test_stage_ten_blocks_missing_director_report_before_upload(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            factory.cfg["features"]["upload_youtube"] = True

            with patch.dict(os.environ, {"SWC_UPLOAD_YOUTUBE": "true"}), \
                    patch.object(factory, "find_folder", return_value=factory.folder), \
                    patch.object(factory, "_check_resources"), \
                    patch.object(factory, "_run_stage") as run_stage:
                with self.assertRaisesRegex(ValidationFailed, "Director review"):
                    factory.run(only_stage=10)

            run_stage.assert_not_called()

    def test_stage_ten_blocks_director_compliance_failure_before_upload(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            factory.cfg["features"]["upload_youtube"] = True
            (factory.folder / "director_review_full.json").write_text(
                json.dumps({
                    "scores": {"overall": 92},
                    "compliance_summary": {"fail": 1, "score": 95},
                    "ai_pass5_prediction": {
                        "readiness_verdict": "PUBLISH_NOW",
                    },
                }),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"SWC_UPLOAD_YOUTUBE": "true"}), \
                    patch.object(factory, "find_folder", return_value=factory.folder), \
                    patch.object(factory, "_check_resources"), \
                    patch.object(factory, "_run_stage") as run_stage:
                with self.assertRaisesRegex(ValidationFailed, "compliance failure"):
                    factory.run(only_stage=10)

            run_stage.assert_not_called()

    def test_stage_ten_runs_only_after_director_gate_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            factory.cfg["features"]["upload_youtube"] = False
            (factory.folder / "director_review_full.json").write_text(
                json.dumps({
                    "scores": {"overall": 88},
                    "compliance_summary": {"fail": 0, "score": 100},
                    "ai_pass5_prediction": {
                        "readiness_verdict": "PUBLISH_NOW",
                    },
                }),
                encoding="utf-8",
            )
            calls = []

            with patch.dict(os.environ, {"SWC_UPLOAD_YOUTUBE": "true"}), \
                    patch.object(factory, "find_folder", return_value=factory.folder), \
                    patch.object(factory, "_check_resources"), \
                    patch.object(
                        factory, "_run_stage",
                        side_effect=lambda number, name, scripts, *args:
                            calls.append((number, name, scripts)),
                    ), \
                    patch.object(factory, "_clean_old_temporary_files"):
                self.assertTrue(factory.run(only_stage=10))

            self.assertEqual(
                calls,
                [(10, "youtube_upload", ["13b_youtube_upload.py"])],
            )

    def test_skipped_thumbnail_stage_still_runs_enabled_final_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            (factory.folder / "documentary_package.json").write_text("{}", encoding="utf-8")
            factory.cfg["features"]["generate_thumbnail"] = False
            factory.cfg["features"]["generate_shorts"] = False
            factory.cfg["validation"]["check_final_compliance"] = True

            with patch.object(factory, "find_folder", return_value=factory.folder), \
                    patch.object(factory, "_check_resources"), \
                    patch.object(factory, "_run_stage") as run_stage, \
                    patch.object(factory, "_clean_old_temporary_files"), \
                    patch("factory.v13.generate_compliance_report", return_value=(True, [])) as gate:
                self.assertTrue(factory.run(only_stage=7))

            run_stage.assert_not_called()
            gate.assert_called_once()

    def test_thumbnail_stage_runs_final_gate_even_when_shorts_are_disabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            (factory.folder / "director_review_full.json").write_text(
                '{"compliance_summary":{"fail":1}}', encoding="utf-8")
            factory.cfg["features"]["generate_shorts"] = False
            factory.cfg["validation"]["check_final_compliance"] = True
            (factory.folder / "documentary_package.json").write_text("{}", encoding="utf-8")
            with patch("factory.v13.generate_compliance_report", return_value=(True, [])) as gate:
                self.assertTrue(factory.validate_review()[0])
                self.assertTrue(factory.validate_thumbnail()[0])
            gate.assert_called_once()

    def test_configured_topic_slug_survives_topic_normalization(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary), topic="Tax", slug="approved-slug")
            self.assertEqual(factory.topic, "How does Tax work?")
            self.assertEqual(factory.slug, "approved-slug")
            self.assertEqual(factory.cfg["video"]["topic_slug"], "approved-slug")

    def test_generated_queue_slug_uses_normalized_topic_without_logger_replacement(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory_config = self.make_factory(Path(temporary))[0].cfg
            factory_config.setdefault("capabilities", {})["batch_queue"] = True
            config_path = Path(temporary) / "config.yaml"
            config_path.write_text(yaml.safe_dump(factory_config), encoding="utf-8")
            with patch("factory.v13.load_topic_queue", return_value={
                    "next_index": 0, "topics": [{"topic": "Tax"}]}):
                factory = Factory(config_path, from_queue=True)
            self.assertEqual(factory.slug, "How_does_Tax_work")
            self.assertEqual(factory.logger.run_id, factory.run_id)

    def test_stage_marker_invalidates_when_input_or_output_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.make_factory(Path(temporary))
            scripts = factory.scripts
            factory.folder = factory.working / factory.slug
            factory.folder.mkdir()
            script = scripts / "fake.py"
            script.write_text("pass\n", encoding="utf-8")
            source, output = factory.folder / "input.json", factory.folder / "output.bin"
            source.write_text("one", encoding="utf-8")
            calls = []

            def action():
                calls.append(1)
                output.write_bytes(b"first" if len(calls) == 1 else b"other")
                return [output]

            def run_stage():
                factory._run_stage(6, "assembly", ["fake.py"], [source],
                                   lambda: [output], action)

            run_stage()
            run_stage()
            self.assertEqual(len(calls), 1)
            output.write_bytes(b"other")
            run_stage()
            self.assertEqual(len(calls), 2)
            source.write_text("two", encoding="utf-8")
            run_stage()
            self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
