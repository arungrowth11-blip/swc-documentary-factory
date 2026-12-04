import tempfile
import unittest
from pathlib import Path

from factory.validate import validate_srt


class EncodingTests(unittest.TestCase):
    def test_utf8_hindi_emoji_edge_punctuation_and_crlf(self):
        captions = (
            "1\r\n00:00:00,000 --> 00:00:02,000\r\n"
            "हिंदी — “quotes” & emoji 🎬\r\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unicode.srt"
            path.write_bytes(captions.encode("utf-8"))
            valid, errors = validate_srt(path)
            self.assertTrue(valid, errors)
            self.assertIn("हिंदी", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
