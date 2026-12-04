import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from factory.errors import ConfigError
from factory.validate import (
    validate_assembly,
    validate_config,
    validate_package,
    validate_script,
    validate_srt,
    validate_upload_metadata,
)

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"


def load_config():
    with (FIXTURES / "sample_config.yaml").open(encoding="utf-8") as stream:
        return yaml.safe_load(stream)


def load_package():
    with (FIXTURES / "sample_package.json").open(encoding="utf-8") as stream:
        return json.load(stream)


class ValidationTests(unittest.TestCase):
    def test_valid_config_and_bad_config(self):
        self.assertTrue(validate_config(load_config()))
        for music_set in ("c", "d", "C", "D"):
            config = load_config()
            config["music_set"] = music_set
            self.assertTrue(validate_config(config))
        config = load_config()
        config["video"]["topic_slug"] = "../unsafe"
        with self.assertRaises(ConfigError):
            validate_config(config)

    def test_config_versions_and_resource_guard_values(self):
        config = load_config()
        config["config_version"] = 3
        config["resource_guards"] = {
            "minimum_free_disk_gb": 5,
            "warn_process_memory_gb": 2,
        }
        self.assertTrue(validate_config(config))
        config["resource_guards"]["minimum_free_disk_gb"] = -1
        with self.assertRaises(ConfigError):
            validate_config(config)

    def test_script_rules(self):
        config = load_config()
        package = load_package()
        valid, errors = validate_script(
            package["script"]["full_text"], package["hook"], config
        )
        self.assertTrue(valid, errors)

    def test_package_rules(self):
        valid, errors = validate_package(load_package(), load_config())
        self.assertTrue(valid, errors)

    def test_subtitle_format_order_and_unicode(self):
        content = (
            "1\r\n00:00:00,000 --> 00:00:01,000\r\nनमस्ते 🌍\r\n\r\n"
            "2\r\n00:00:01,100 --> 00:00:02,000\r\nTax — कर\r\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "captions.srt"
            path.write_bytes(content.encode("utf-8"))
            self.assertEqual(validate_srt(path), (True, []))
            path.write_text(
                "1\n00:00:02,000 --> 00:00:03,000\nlate\n\n"
                "2\n00:00:01,000 --> 00:00:02,000\nearly\n",
                encoding="utf-8",
            )
            valid, errors = validate_srt(path)
            self.assertFalse(valid)
            self.assertTrue(any("monotonic" in error for error in errors))

    def test_upload_metadata_checks_topic_and_thumbnail(self):
        valid, errors = validate_upload_metadata(load_package(), load_config())
        self.assertTrue(valid, errors)
        package = load_package()
        package["seo"]["description"] = "Unrelated description."
        valid, errors = validate_upload_metadata(package, load_config())
        self.assertFalse(valid)
        self.assertTrue(any("topic keywords" in error for error in errors))

    def test_assembly_checks_probe_exit_and_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "final.mp4"
            video.write_bytes(b"not-probed-in-this-unit-test")
            success = type("Process", (), {"returncode": 0, "stdout": "10.0", "stderr": ""})()
            with patch("factory.validate.subprocess.run", return_value=success):
                valid, errors = validate_assembly(video, load_config(), reference_duration=10)
                self.assertTrue(valid, errors)
            failed = type("Process", (), {"returncode": 1, "stdout": "", "stderr": "probe error"})()
            with patch("factory.validate.subprocess.run", return_value=failed):
                valid, errors = validate_assembly(video, load_config(), reference_duration=10)
                self.assertFalse(valid)
                self.assertIn("ffprobe failed", errors[0])


if __name__ == "__main__":
    unittest.main()
