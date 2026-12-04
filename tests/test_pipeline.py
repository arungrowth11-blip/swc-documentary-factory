import json
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from factory.v13 import Factory, _file_signature
from factory.factory_logging import FactoryLogger
from factory.errors import ConfigError, ValidationFailed

ROOT = Path(__file__).resolve().parent


class StageRunnerTests(unittest.TestCase):
    def create_factory(self, root):
        working = root / "working"
        scripts = root / "scripts"
        vault = root / "vault"
        music = vault / "music"
        pixabay = vault / "pixabay"
        for directory in (working, scripts, music, pixabay):
            directory.mkdir(parents=True, exist_ok=True)

        config = yaml.safe_load(
            (ROOT / "fixtures" / "sample_config.yaml").read_text(encoding="utf-8")
        )
        config["paths"].update(
            working_dir=str(working),
            scripts_dir=str(scripts),
            logs_dir=str(root / "logs"),
            metrics_dir=str(root / "metrics"),
            vault_dir=str(vault),
            env_file=str(root / ".env"),
        )
        config["assets"].update(vault_path=str(pixabay), music_dir=str(music))
        config_path = root / "config.yaml"
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        factory = Factory(config_path)
        factory.folder = working / "run_StepUpBasis"
        factory.folder.mkdir()
        return factory, scripts

    def test_stage_markers_skip_only_unchanged_valid_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            factory, scripts = self.create_factory(root)
            script = scripts / "fake_stage.py"
            script.write_text("print('fake')\n", encoding="utf-8")
            stage_folder = factory.folder
            input_file = stage_folder / "input.json"
            input_file.write_text('{"version": 1}', encoding="utf-8")
            output_file = stage_folder / "output.bin"
            calls = []

            def action():
                calls.append(1)
                output_file.write_bytes(b"stage output")
                return [output_file]

            def run_stage():
                factory._run_stage(
                    1,
                    "fake",
                    ["fake_stage.py"],
                    [input_file],
                    lambda: [output_file],
                    action,
                )

            run_stage()
            marker = stage_folder / ".stage_complete_fake.json"
            saved = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(saved["output_size"], output_file.stat().st_size)
            self.assertIn("duration_s", saved)

            run_stage()
            self.assertEqual(len(calls), 1)

            input_file.write_text('{"version": 2}', encoding="utf-8")
            run_stage()
            self.assertEqual(len(calls), 2)

            factory.force = True
            run_stage()
            self.assertEqual(len(calls), 3)

    def test_stage_output_validators_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.create_factory(Path(temporary))
            valid, _ = factory.validate_graphics()
            self.assertFalse(valid)
            graphics = factory.folder / "graphics_output"
            graphics.mkdir()
            (graphics / "graphic.mp4").write_bytes(b"graphic")
            (factory.folder / "documentary_package.json").write_text(
                '{"shotlist":[]}', encoding="utf-8")
            self.assertTrue(factory.validate_graphics()[0])

            (factory.folder / "voice_en.mp3").write_bytes(b"audio")
            self.assertTrue(factory.validate_voice()[0])
            self.assertFalse(factory.validate_map()[0])

            review = factory.folder / "director_review_full.json"
            review.write_text('{"compliance_summary":{"fail":1}}', encoding="utf-8")
            factory.cfg["validation"]["check_final_compliance"] = False
            self.assertTrue(factory.validate_review()[0])
            review.write_text('{"compliance_summary":{"fail":0}}', encoding="utf-8")
            self.assertTrue(factory.validate_review()[0])

            subtitles = (
                "1\n00:00:00,000 --> 00:00:01,000\ncaption\n\n"
            )
            (factory.folder / "subtitles_en.srt").write_text(subtitles, encoding="utf-8")
            (factory.folder / "subtitles_hi.srt").write_text(subtitles, encoding="utf-8")
            self.assertTrue(factory.validate_subtitles()[0])

            thumbs = factory.folder / "thumbnails"
            self.assertTrue(factory.validate_thumbnail()[0])
            thumbs.mkdir()
            (thumbs / "thumbnail_v1.jpg").write_bytes(b"image")
            factory.cfg["validation"]["check_thumbnail_variants"] = True
            self.assertTrue(factory.validate_thumbnail()[0])

            shorts = factory.folder / "shorts"
            shorts.mkdir()
            for index in range(1, 4):
                (shorts / f"short{index}.mp4").write_bytes(b"video")
            (factory.folder / "shorts_meta.txt").write_text("metadata", encoding="utf-8")
            self.assertTrue(factory.validate_shorts()[0])

    def test_stage_metrics_record_success_and_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, scripts = self.create_factory(Path(temporary))
            (scripts / "fake_stage.py").write_text("pass\n", encoding="utf-8")
            output = factory.folder / "output.bin"
            factory._run_stage(
                1,
                "metrics-success",
                ["fake_stage.py"],
                [],
                lambda: [output],
                lambda: (output.write_bytes(b"ok") and [output]),
            )
            metrics = next((Path(temporary) / "metrics").glob("*.json"))
            records = json.loads(metrics.read_text(encoding="utf-8"))
            self.assertTrue(records[0]["success"])
            self.assertEqual(records[0]["retry_count"], 0)

            with self.assertRaises(ValidationFailed):
                factory._run_stage(
                    2,
                    "metrics-failure",
                    ["fake_stage.py"],
                    [],
                    lambda: [output],
                    lambda: (_ for _ in ()).throw(
                        ValidationFailed("metrics-failure", "invalid", "repair output")
                    ),
                )
            records = json.loads(metrics.read_text(encoding="utf-8"))
            self.assertFalse(records[-1]["success"])
            self.assertIn("invalid", records[-1]["error"])

    def test_signature_includes_content_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "input.bin"
            path.write_bytes(b"x" * 32)
            signature = _file_signature(path)
            self.assertEqual(signature["sha256"], hashlib.sha256(b"x" * 32).hexdigest())

    def test_logger_includes_run_id_in_both_formats(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            text_path = root / "text.log"
            FactoryLogger(text_path, run_id="run-123").log("voice", "INFO", "started")
            self.assertIn("[run-123]", text_path.read_text(encoding="utf-8"))
            json_path = root / "json.log"
            FactoryLogger(json_path, log_format="json", run_id="run-123").log(
                "voice", "INFO", "started"
            )
            event = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(event["run_id"], "run-123")

    def test_diagnose_checks_local_tools_without_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.create_factory(Path(temporary))
            Path(factory.cfg["paths"]["env_file"]).touch()
            with patch("factory.v13.shutil.disk_usage", return_value=SimpleNamespace(free=10 * 1024**3)):
                with patch("factory.v13.shutil.which", return_value="C:/tools/ffmpeg.exe"):
                    self.assertTrue(factory.diagnose())

    def test_resource_guard_stops_when_disk_is_low(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.create_factory(Path(temporary))
            with patch("factory.v13.shutil.disk_usage", return_value=SimpleNamespace(free=100)):
                with self.assertRaises(ConfigError):
                    factory._check_resources()

    def test_cleanup_removes_only_stale_temporary_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary:
            factory, _ = self.create_factory(Path(temporary))
            old_file = factory.working / "old.partial"
            new_file = factory.working / "new.tmp"
            ordinary_file = factory.working / "keep.mp4"
            for path in (old_file, new_file, ordinary_file):
                path.write_bytes(b"data")
            old_time = time.time() - 30 * 24 * 60 * 60
            os.utime(old_file, (old_time, old_time))
            factory._clean_old_temporary_files()
            self.assertFalse(old_file.exists())
            self.assertTrue(new_file.exists())
            self.assertTrue(ordinary_file.exists())


if __name__ == "__main__":
    unittest.main()
