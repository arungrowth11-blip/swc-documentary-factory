import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

from kaggle_notebooks.prepare_kaggle_package import build_payload, locate_package


class KagglePackageTests(unittest.TestCase):
    def test_build_payload_remaps_external_clips_and_excludes_secrets(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in (
                "factory",
                "scripts",
                "visualkit",
                "assets/fonts",
                "vault/music/set_a",
                "vault/pixabay",
                "config",
                "working/2026-01-01_topic",
            ):
                (root / relative).mkdir(parents=True, exist_ok=True)
            (root / "factory" / "upload_gate.py").write_text(
                "def check(): return True\n", encoding="utf-8"
            )
            (root / "scripts" / "10b_v6_final.py").write_text(
                "print('render')\n", encoding="utf-8"
            )
            for index in (1, 2, 3):
                (root / "vault" / "music" / "set_a" / f"music_act{index}.mp3").write_bytes(
                    b"a"
                )
            package = root / "working" / "2026-01-01_topic"
            (package / "documentary_package.json").write_text(
                json.dumps({"topic": "topic", "shotlist": []}), encoding="utf-8"
            )
            (package / "youtube_token.json").write_text(
                '{"refresh_token":"must-not-be-packaged"}', encoding="utf-8"
            )
            (package / "clips_mapping.json").write_text(
                json.dumps({"shot_1": "clip.mp4", "shot_2": "clip.mp4"}),
                encoding="utf-8",
            )
            (root / "vault" / "pixabay" / "clip.mp4").write_bytes(b"clip")
            (root / "config" / ".env").write_text(
                "GEMINI_API_KEY=must-not-be-packaged\n", encoding="utf-8"
            )
            config = {
                "video": {"topic": "topic", "topic_slug": "topic"},
                "assets": {"vault_path": "vault/pixabay", "music_dir": "vault/music"},
                "features": {"upload_youtube": False},
                "paths": {},
                "provider_api_key": "must-not-be-packaged",
            }
            config_path = root / "factory" / "config.yaml"
            config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
            archive_path = root / "payload.zip"

            build_payload(root, package, config_path, archive_path)

            with zipfile.ZipFile(archive_path) as archive:
                names = archive.namelist()
                self.assertFalse(any(name.endswith("/config/.env") for name in names))
                config_member = "swc/factory/cloud_config.yaml"
                packaged_config = yaml.safe_load(archive.read(config_member))
                self.assertEqual(packaged_config["paths"]["working_dir"], "working")
                self.assertNotIn("provider_api_key", packaged_config)
                self.assertFalse(any("youtube_token" in name for name in names))
                mapping = json.loads(
                    archive.read(
                        "swc/working/2026-01-01_topic/clips_mapping.json"
                    )
                )
                self.assertEqual(mapping["shot_1"], "_cloud_media/shot_1.mp4")
                self.assertEqual(mapping["shot_2"], mapping["shot_1"])
                self.assertEqual(
                    archive.read(
                        "swc/working/2026-01-01_topic/_cloud_media/shot_1.mp4"
                    ),
                    b"clip",
                )

    def test_locate_package_accepts_timestamped_topic_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "working" / "2026-01-01_topic"
            package.mkdir(parents=True)
            (package / "documentary_package.json").write_text("{}", encoding="utf-8")

            self.assertEqual(
                locate_package(package.parent, "topic"),
                package,
            )


if __name__ == "__main__":
    unittest.main()
