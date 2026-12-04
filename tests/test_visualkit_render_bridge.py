import importlib.util
import io
import json
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "visualkit_render_bridge", ROOT / "factory" / "visualkit_render_bridge.py"
)
BRIDGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BRIDGE)


def _fake_visualkit(export_to_video):
    module = types.ModuleType("visualkit")

    class FakeClip:
        def __init__(self, **kwargs):
            pass

    class FakeTime:
        @staticmethod
        def from_seconds(value):
            return value

    class FakeTimeline:
        def add_clip(self, clip, track_index):
            pass

        def export_to_video(self, output_path, resolution):
            export_to_video(output_path, resolution)

    module.CodedVisualClip = FakeClip
    module.TextClip = FakeClip
    module.TextStyle = FakeClip
    module.Time = FakeTime
    module.Timeline = FakeTimeline
    return module


class VisualkitRenderBridgeTests(unittest.TestCase):
    def test_timed_out_export_returns_failure(self):
        finished = threading.Event()

        def slow_export(output_path, resolution):
            time.sleep(0.05)
            finished.set()

        with tempfile.TemporaryDirectory() as temporary:
            spec_path = Path(temporary) / "spec.json"
            spec_path.write_text(json.dumps({"type": "text", "text": "test"}))
            output_path = Path(temporary) / "clip.mp4"
            stderr = io.StringIO()
            with patch.dict(sys.modules, {"visualkit": _fake_visualkit(slow_export)}):
                with patch.object(BRIDGE, "RENDER_TIMEOUT_SECONDS", 0.005):
                    with redirect_stderr(stderr):
                        result = BRIDGE.main(str(spec_path), str(output_path))
            self.assertEqual(result, 1)
            self.assertIn("[bridge] TIMEOUT", stderr.getvalue())
            self.assertTrue(finished.wait(1))


if __name__ == "__main__":
    unittest.main()
