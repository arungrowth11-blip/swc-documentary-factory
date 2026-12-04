import importlib.util
import tempfile
import unittest
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parent.parent


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ASSEMBLY = load_module("assembly_cta_end_screen", "scripts/10b_v6_final.py")
THUMBNAIL = load_module("thumbnail_palette", "scripts/16c_quick_thumbnail.py")
SCRIPT_GENERATOR = load_module("script_cta_validation", "scripts/01_generate_script.py")


class CtaEndScreenTests(unittest.TestCase):
    def test_storyboard_cta_visuals_are_suppressed(self):
        self.assertTrue(ASSEMBLY.is_cta_visual_shot({"section": "cta"}))
        self.assertTrue(ASSEMBLY.is_cta_visual_shot({
            "section": "act2", "graphic_description": "Subscribe button"
        }))
        self.assertFalse(ASSEMBLY.is_cta_visual_shot({
            "section": "act2", "graphic_description": "A tax filing chart"
        }))

    def test_end_screen_fades_over_last_two_seconds_and_runs_for_fifteen(self):
        graph = ASSEMBLY.build_end_screen_filter(100)
        self.assertIn("stop_duration=15", graph)
        self.assertIn("fade=t=in:st=0:d=2:alpha=1", graph)
        self.assertIn("setpts=PTS-STARTPTS+98.000/TB", graph)
        self.assertIn("[vbase][endscreen]overlay", graph)

    def test_end_screen_image_uses_branded_palette(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = ASSEMBLY.create_branded_end_screen(
                Path(temporary) / "end_screen.png", 640, 360
            )
            with Image.open(path) as image:
                self.assertEqual(image.size, (640, 360))
                self.assertFalse(THUMBNAIL.has_green_palette_element(image))

    def test_thumbnail_green_detection_and_black_gold_regeneration(self):
        green_frame = Image.new("RGB", (128, 72), (20, 180, 30))
        self.assertTrue(THUMBNAIL.has_green_palette_element(green_frame))
        corrected = THUMBNAIL.apply_black_gold_palette(green_frame)
        self.assertFalse(THUMBNAIL.has_green_palette_element(corrected))

    def test_final_cta_requires_a_40_to_50_word_integrated_paragraph(self):
        valid_ending = (
            "The law did not fail. It worked as written. That changes how this "
            "story looks. If you want more reporting that follows the documents "
            "behind wealth and power, subscribe to Sovereign Wealth Corp. "
            "The next story begins with another filing."
        )
        valid, issues = SCRIPT_GENERATOR.validate_integrated_cta(valid_ending)
        self.assertTrue(valid, issues)
        invalid, issues = SCRIPT_GENERATOR.validate_integrated_cta(
            "The story ends here. Subscribe for more."
        )
        self.assertFalse(invalid)
        self.assertTrue(any("40-50" in issue for issue in issues))


if __name__ == "__main__":
    unittest.main()
