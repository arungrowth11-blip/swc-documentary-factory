import json
import ast
from contextlib import redirect_stdout
import io
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from scripts.repair_engine import _number_to_words


ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "08b_generate_graphics_universal.py"
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def _load_graphics_functions(
    *function_names, extra_globals=None, constant_names=()
):
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    definitions = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
    }
    selected = [definitions[name] for name in function_names]
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        assigned_names = {
            target.id
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        if assigned_names & set(constant_names):
            selected.append(node)
    namespace = {
        "re": re,
        "math": math,
        "unicodedata": unicodedata,
        "Image": Image,
        "ImageDraw": ImageDraw,
        "ImageFilter": ImageFilter,
        "ImageFont": ImageFont,
        "Path": Path,
    }
    namespace.update(extra_globals or {})
    exec(
        compile(ast.Module(body=selected, type_ignores=[]), str(SCRIPT), "exec"),
        namespace,
    )
    return namespace


class GraphicsDataEnrichmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graphics = _load_graphics_functions(
            "_normalize_ascii_text",
            "_ascii_safe_log",
            "_clean_visual_text",
            "_shot_context_values",
            "_shot_display_title",
            "_text_width",
            "_wrap_text_to_width",
            "_fit_text_block",
            "_draw_fitted_text",
            "load_font",
            "draw_title_banner",
            "make_background",
            "_derive_visual_labels",
            "_is_generic_visual_label",
            "_iter_visual_text_values",
            "_shot_fact_texts",
            "_package_document",
            "_truth_ledger_entries",
            "_shot_source_ids",
            "_semantic_fact_tokens",
            "_related_truth_ledger_entries",
            "_ledger_entry_by_source_id",
            "_relevant_package_texts",
            "_visual_context_texts",
            "_metric_label_near",
            "_format_metric_value",
            "_parse_percent_words",
            "_extract_percentage_claims",
            "_extract_metric_facts_from_text",
            "_parse_chart_value",
            "_explicit_chart_metrics",
            "_metric_labels_related",
            "_structured_chart_conflicts_with_ledger",
            "_metric_facts_for_shot",
            "_inferred_chart_series",
            "_valid_chart_series",
            "_chart_series",
            "_extract_date_labels",
            "_extract_named_entities",
            "_extract_flow_steps",
            "_source_card_fields",
            "_chart_display_title",
            "_chart_render_metadata_for_package",
            "_chart_render_metadata",
            "_draw_chart_metadata",
            "_warn_incomplete_chart_metadata",
            "gen_source_card",
            "gen_flow_diagram",
            "_normalize_chart_match_text",
            "_chart_label_matches_text",
            constant_names=(
                "_AMOUNT_SCALE_FACTORS",
                "_FACT_GENERIC_TERMS",
                "_UNIQUE_TOPIC_TERMS",
                "_PERCENT_WORD_VALUES",
                "_PERCENT_WORD_PATTERN",
            ),
            extra_globals={
                "W": 3840,
                "H": 2160,
                "BLACK": (0, 0, 0),
                "GOLD": (212, 175, 55),
                "GOLD_LIGHT": (245, 220, 130),
                "GOLD_DARK": (139, 115, 35),
                "WHITE": (240, 240, 240),
                "GREY": (120, 120, 120),
            },
        )

    def setUp(self):
        self.package = {
            "topic": "Federal estate tax rules",
            "research": {
                "truth_ledger": [
                    {
                        "claim": (
                            "The federal estate tax applies only to estates "
                            "exceeding the exemption threshold, which was "
                            "$13.61 million per individual in 2024."
                        ),
                        "context": (
                            "Federal estate tax exemption for U.S. citizens; "
                            "married couples can combine exemptions to "
                            "$27.22 million."
                        ),
                        "source": "Internal Revenue Service",
                        "source_tier": "1",
                        "date": "2024",
                        "confidence": "HIGH",
                        "source_id": "SRC-0001",
                    },
                    {
                        "claim": (
                            "The estate tax raised about $33 billion in "
                            "federal revenue in 2023, less than 1% of total "
                            "federal revenue."
                        ),
                        "context": (
                            "Historical Tables, Budget of the U.S. "
                            "Government, FY2024; estate tax receipts."
                        ),
                        "source": "Office of Management and Budget",
                        "source_tier": "1",
                        "date": "2023",
                        "confidence": "HIGH",
                        "source_id": "SRC-0013",
                    },
                    {
                        "claim": (
                            "The filing shows that the estate tax raises "
                            "about twenty billion dollars a year, less than "
                            "one percent of federal revenue."
                        ),
                        "context": "",
                        "source": "Script (LLM-generated)",
                        "source_tier": "3",
                        "date": "2026",
                        "confidence": "MEDIUM",
                        "source_id": "SRC-SCRIPT-034",
                    },
                ]
            },
        }
        self.graphics["package"] = self.package

    def test_partial_chart_uses_matching_ledger_values_and_labels(self):
        shot = {
            "shot_id": "exemption-chart",
            "graphic_type": "bar_chart",
            "description": (
                "Federal estate tax exemption for individuals and married "
                "couples in 2024."
            ),
            "chart_data": {
                "labels": ["Individuals", "Married couples"],
                "source_id": "SRC-0001",
            },
        }
        series = self.graphics["_chart_series"](shot, self.package)

        self.assertEqual(
            series,
            [
                ("Individual exemption", 13_610_000.0),
                ("Married-couple exemption", 27_220_000.0),
            ],
        )

    def test_partial_structured_series_is_completed_only_when_ledger_matches(self):
        matching = {
            "description": (
                "Estate tax exemption per individual and married couple."
            ),
            "data": [{"label": "Individuals", "value": "$13.61M"}],
            "chart_data": {"source_id": "SRC-0001"},
        }
        conflicting = {
            "description": (
                "Estate tax exemption per individual and married couple."
            ),
            "data": [{"label": "Individuals", "value": "$12.06M"}],
            "chart_data": {"source_id": "SRC-0001"},
        }

        self.assertEqual(
            self.graphics["_chart_series"](matching, self.package),
            [
                ("Individuals", 13_610_000.0),
                ("Married-couple exemption", 27_220_000.0),
            ],
        )
        self.assertEqual(
            self.graphics["_chart_series"](conflicting, self.package),
            [("Individuals", 12_060_000.0)],
        )

    def test_revenue_chart_prefers_topic_matched_official_ledger(self):
        shot = {
            "shot_id": "revenue-chart",
            "graphic_type": "bar_chart",
            "information_beat": (
                "The filing shows that the estate tax raises about twenty "
                "billion dollars a year, less than one percent of federal "
                "revenue."
            ),
            "visual_metaphor": (
                "bar chart of estate tax revenue vs total federal revenue"
            ),
            "graphic_description": (
                "Compare $20 billion in estate tax revenue with $4 trillion "
                "in total federal revenue."
            ),
            "chart_data": {
                "source_id": "SRC-0001",
                "source": "Internal Revenue Service",
                "date_range": "2024",
            },
        }
        facts = self.graphics["_metric_facts_for_shot"](
            shot, self.package
        )
        metadata = self.graphics["_chart_render_metadata_for_package"](
            shot, self.package
        )

        self.assertEqual(
            [(fact["display"], fact["source"]) for fact in facts],
            [
                ("$33B", "Office of Management and Budget"),
                ("<1%", "Office of Management and Budget"),
            ],
        )
        self.assertEqual(metadata["source"], "Office of Management and Budget")
        self.assertEqual(metadata["date_range"], "2023")
        self.assertNotIn("what does this chart show", metadata["title_question"].casefold())
        self.assertEqual(self.graphics["_chart_series"](shot, self.package), [])

    def test_source_card_hydrates_missing_citation_from_ledger(self):
        shot = {
            "information_beat": "Source card for IRS exemption data",
            "source_card": {"source_id": "SRC-0001"},
        }
        fields = self.graphics["_source_card_fields"](shot, self.package)

        self.assertEqual(fields["claim"], self.package["research"]["truth_ledger"][0]["claim"])
        self.assertEqual(fields["source"], "Internal Revenue Service")
        self.assertEqual(fields["date"], "2024")
        self.assertEqual(fields["source_tier"], "1")

    def test_metric_dates_and_named_entities_are_extracted(self):
        text = (
            "IRS records show valuation discounts of twenty to forty "
            "percent in 2024. The GRAT is used in South Dakota."
        )
        facts = self.graphics["_extract_metric_facts_from_text"](text)
        dates = self.graphics["_extract_date_labels"]([text])
        entities = self.graphics["_extract_named_entities"]([text])

        self.assertEqual([(fact["display"], fact["label"]) for fact in facts], [
            ("20-40%", "Valuation discount"),
        ])
        self.assertEqual(dates, ["2024"])
        self.assertIn("IRS", entities)
        self.assertIn("GRAT", entities)
        self.assertIn("South Dakota", entities)

    def test_flow_diagram_recovers_clear_steps_from_arrow_descriptions(self):
        shot = {
            "graphic_description": (
                'Arrows from the Grantor to the GRAT (labeled '
                '"initial contribution"), a looping arrow from the GRAT '
                'back to the Grantor representing the annuity payments, '
                'and a final arrow from the GRAT to the Beneficiaries '
                'labeled "remainder interest".'
            )
        }
        steps = self.graphics["_extract_flow_steps"](shot)

        self.assertEqual(len(steps), 3)
        self.assertIn("Grantor to GRAT - initial contribution", steps[0])
        self.assertIn("GRAT to Grantor - annuity payments", steps[1])
        self.assertIn("GRAT to Beneficiaries - remainder interest", steps[2])

    def test_source_and_flow_generators_render_without_missing_field_crashes(self):
        source_image = self.graphics["gen_source_card"]({
            "information_beat": "Source card for IRS exemption data",
            "source_card": {"source_id": "SRC-0001"},
        })
        flow_image = self.graphics["gen_flow_diagram"]({
            "graphic_description": (
                'Arrows from the Grantor to the GRAT (labeled '
                '"initial contribution"), a looping arrow from the GRAT '
                'back to the Grantor representing the annuity payments, '
                'and a final arrow from the GRAT to the Beneficiaries '
                'labeled "remainder interest".'
            )
        })

        self.assertEqual(source_image.size, (3840, 2160))
        self.assertEqual(flow_image.size, (3840, 2160))

    def test_partial_chart_metadata_is_reported_without_rejecting_values(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.graphics["_warn_incomplete_chart_metadata"](
                {"shot_id": "unattributed-chart"},
                {
                    "source": "",
                    "date_range": "",
                    "denominator": "",
                },
                "%",
            )

        self.assertIn("INCOMPLETE DATA", output.getvalue())
        self.assertIn("rendering supplied chart values", output.getvalue())


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg and ffprobe are required")
class GraphicsAnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.output_dir = Path(cls.temporary.name)
        package_file = cls.output_dir / "documentary_package.json"
        cls.package_file = package_file
        package_file.write_text(
            json.dumps({
                "topic": "Animation test",
                "shotlist": [
                    {
                        "shot_id": "01_Chart_Animation",
                        "source": "graphic",
                        "graphic_type": "bar_chart",
                        "graphic_description": "Tax rates by income",
                        "visual_metaphor": "TAX RATES",
                        "visual_adds": "Shows the rate gap between worker and executive groups.",
                        "data": [
                            {"label": "Workers", "value": 20},
                            {"label": "Executives", "value": 8},
                        ],
                        "unit": "%",
                        "data_source": "SRC-0001",
                        "chart_data": {
                            "labels": ["Workers", "Executives"],
                            "values": [20, 8],
                            "unit": "%",
                            "source_id": "SRC-0001",
                            "source": "Sample Tax Study, 2024",
                            "denominator": "federal taxes / income",
                            "date_range": "2020-2024",
                            "title_question": "How do worker and executive tax rates compare?",
                        },
                    },
                    {
                        "shot_id": "02_Number_Animation",
                        "source": "graphic",
                        "graphic_type": "big_number",
                        "graphic_description": "$10B tax savings",
                        "visual_metaphor": "TAX SAVINGS",
                        "visual_adds": "Makes the reported savings amount immediately visible.",
                    },
                    {
                        "shot_id": "03_Incomplete_Chart",
                        "source": "graphic",
                        "graphic_type": "bar_chart",
                        "visual_adds": "Shows a separate retiree and investor comparison.",
                        "data": [
                            {"label": "Retirees", "value": 2},
                            {"label": "Investors", "value": 4},
                        ],
                        "unit": "%",
                    },
                    {
                        "shot_id": "04_GRAT_Money_Flow",
                        "source": "graphic",
                        "graphic_type": "concept",
                        "mechanism": "GRAT trust annuity",
                        "metaphor": "Assets in, remainder out",
                        "graphic_description": (
                            "Assets enter the trust, an annuity goes back to the "
                            "grantor, and the remainder goes to beneficiaries."
                        ),
                        "visual_adds": "Makes the three-stage asset flow visible.",
                    },
                    {
                        "shot_id": "05_Foundation_Distribution",
                        "source": "graphic",
                        "graphic_type": "concept",
                        "mechanism": "private foundation distribution",
                        "graphic_description": "5% annual distribution and 95% retained growth",
                        "visual_adds": "Shows the distribution and retained growth proportions.",
                    },
                    {
                        "shot_id": "06_Tax_Loophole",
                        "source": "graphic",
                        "graphic_type": "concept",
                        "mechanism": "tax loophole before and after comparison",
                        "graphic_description": "Without trust tax compared with zero tax",
                        "tax_without": 250000,
                        "visual_adds": "Contrasts the tax outcomes before and after the strategy.",
                    },
                    {
                        "shot_id": "07_South_Dakota_Jurisdiction",
                        "source": "graphic",
                        "graphic_type": "concept",
                        "mechanism": "South Dakota asset protection jurisdiction",
                        "graphic_description": "South Dakota jurisdiction",
                        "visual_adds": "Locates the state behind the legal strategy.",
                    },
                    {
                        "shot_id": "08_Title_Card_Fallback",
                        "source": "graphic",
                        "graphic_type": "title_card",
                        "graphic_description": "The hidden rule behind wealth",
                        "information_beat": "The hidden rule",
                        "visual_adds": "Emphasizes the transition into the next act.",
                        "duration": 8,
                    },
                ],
                "script": {
                    "full_text": (
                        "Workers paid 20 percent of income. "
                        "Executives paid 8 percent of income."
                    )
                },
            }),
            encoding="utf-8",
        )
        environment = os.environ.copy()
        environment["SWC_PACKAGE_DIR"] = str(cls.output_dir)
        # Let FFmpeg use the runner's available CPU threads. A forced
        # single-thread encoder made this full-HD animation fixture fragile
        # on contended hosted runners.
        environment["SWC_FFMPEG_THREADS"] = "0"
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUNBUFFERED"] = "1"
        try:
            result = subprocess.run(
                [sys.executable, "-u", str(SCRIPT)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                timeout=480,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            raise RuntimeError(
                "Graphics generator exceeded its 480-second test budget. "
                "Last subprocess output:\\n"
                f"{stdout[-2000:]}\\n{stderr[-2000:]}"
            ) from exc
        if result.returncode:
            raise RuntimeError(
                f"Graphics generator failed:\n{result.stdout[-1000:]}\n"
                f"{result.stderr[-1000:]}"
            )
        cls.stdout = result.stdout

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def assert_animated_mp4(self, shot_id):
        video = self.output_dir / "graphics_output" / f"{shot_id}.mp4"
        self.assertTrue(video.is_file())
        probe = subprocess.run(
            [
                FFPROBE, "-v", "error", "-show_entries",
                "stream=codec_name,pix_fmt,width,height", "-show_entries",
                "format=duration", "-of", "json", str(video),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        metadata = json.loads(probe.stdout)
        stream = metadata["streams"][0]
        self.assertEqual(stream["codec_name"], "h264")
        self.assertEqual(stream["pix_fmt"], "yuv420p")
        self.assertEqual((stream["width"], stream["height"]), (1920, 1080))
        self.assertAlmostEqual(float(metadata["format"]["duration"]), 4, delta=0.1)

        corner = subprocess.run(
            [
                FFMPEG, "-v", "error", "-i", str(video),
                "-vf", "select='eq(n,95)',crop=2:2:0:0", "-frames:v", "1",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
            ],
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
        self.assertEqual(len(corner), 12)
        self.assertLessEqual(max(corner), 8)

        frame_hashes = subprocess.run(
            [
                FFMPEG, "-v", "error", "-i", str(video),
                "-vf", "select='eq(n,0)+eq(n,24)+eq(n,48)+eq(n,95)',scale=64:36",
                "-f", "framemd5", "-",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
        hashes = [
            line.rsplit(",", 1)[-1].strip()
            for line in frame_hashes.splitlines()
            if line and not line.startswith("#")
        ]
        self.assertGreater(len(set(hashes)), 1)

    def test_chart_bars_animate_in(self):
        self.assert_animated_mp4("01_Chart_Animation")

    def test_number_text_slides_in(self):
        self.assert_animated_mp4("02_Number_Animation")

    def test_incomplete_chart_metadata_draws_visible_warning(self):
        self.assertIn("INCOMPLETE DATA", self.stdout)
        self.assert_animated_mp4("03_Incomplete_Chart")

    def test_mechanisms_route_to_animated_diagrams_and_cards_stay_short(self):
        expected_routes = {
            "04_GRAT_Money_Flow": "trust_flow",
            "05_Foundation_Distribution": "foundation_distribution",
            "06_Tax_Loophole": "tax_loophole",
            "07_South_Dakota_Jurisdiction": "jurisdiction_map",
            "08_Title_Card_Fallback": "title_card",
        }
        package = json.loads(self.package_file.read_text(encoding="utf-8"))
        shots = {shot["shot_id"]: shot for shot in package["shotlist"]}
        for shot_id, expected_route in expected_routes.items():
            self.assertEqual(shots[shot_id]["visual_route"], expected_route)
            self.assert_animated_mp4(shot_id)
        self.assertLessEqual(shots["08_Title_Card_Fallback"]["duration"], 4)


class GraphicsPercentagePreflightTests(unittest.TestCase):
    def test_narration_chart_percentage_sync_preserves_claim_context(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        constants = {"_PERCENT_WORD_VALUES", "_PERCENT_WORD_PATTERN"}
        functions = {
            "_parse_percent_words",
            "_extract_percentage_claims",
            "_normalize_chart_match_text",
            "_chart_label_matches_text",
            "_chart_claim_context",
            "_force_narration_to_chart",
        }
        selected = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in functions:
                selected.append(node)
            elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in constants
                for target in node.targets
            ):
                selected.append(node)
        namespace = {"re": re, "_number_to_words": _number_to_words}
        module = ast.Module(body=selected, type_ignores=[])
        exec(compile(module, str(SCRIPT), "exec"), namespace)

        spoken = (
            "Workers paid twenty-two percent while executives paid eight percent."
        )
        synced_spoken = namespace["_force_narration_to_chart"](
            spoken, 20.6, "Workers"
        )
        self.assertEqual(
            synced_spoken,
            "Workers paid twenty point six percent while executives paid eight percent.",
        )

        digits = "Workers paid 22% while executives paid 8%."
        synced_digits = namespace["_force_narration_to_chart"](
            digits, 20.6, "Workers"
        )
        self.assertEqual(synced_digits, "Workers paid 20.6% while executives paid 8%.")
        self.assertNotIn(
            'raise ValueError(f"Chart/narration percentage mismatch before rendering:',
            SCRIPT.read_text(encoding="utf-8"),
        )


class VisualHardeningTests(unittest.TestCase):
    def test_generic_meta_phrases_are_not_used_as_visual_labels(self):
        namespace = _load_graphics_functions(
            "_normalize_ascii_text",
            "_clean_visual_text",
            "_shot_context_values",
            "_derive_visual_labels",
        )
        labels = namespace["_derive_visual_labels"](
            {
                "chart_data": {
                    "labels": ["Bar Chart", "Flow Diagram", "Source Card"],
                },
                "title": "Does Chart",
                "graphic_description": "Source card",
                "visual_adds": "Flow diagram",
            },
            3,
            ("CONTEXT", "KEY FACTOR", "OUTCOME"),
        )
        self.assertEqual(labels, ["CONTEXT", "KEY FACTOR", "OUTCOME"])

    def test_meaningful_context_survives_generic_phrase_filter(self):
        namespace = _load_graphics_functions(
            "_normalize_ascii_text",
            "_clean_visual_text",
            "_shot_context_values",
            "_derive_visual_labels",
        )
        labels = namespace["_derive_visual_labels"](
            {"graphic_description": "The bar chart shows annual income growth"},
            2,
            ("CONTEXT", "OUTCOME"),
        )
        self.assertEqual(labels, ["annual income", "growth"])

    def test_cinematic_prompt_is_ascii_documentary_and_explicitly_text_free(self):
        namespace = _load_graphics_functions(
            "_normalize_ascii_text",
            "_cinematic_documentary_prompt",
        )
        prompt = namespace["_cinematic_documentary_prompt"](
            "Investigative archive of a $10B family transfer in 2024, "
            "shown as a bar chart with forms, tables, letters, words, "
            "numbers, stamps, watermarks, and signage"
        )
        self.assertTrue(prompt.isascii())
        subject = prompt.split(", premium", 1)[0].casefold()
        self.assertNotRegex(subject, r"\$|\b\d")
        for data_term in (
            "percent", "billion", "chart", "table", "form", "letters",
            "words", "numbers", "stamps", "watermarks", "signage",
        ):
            self.assertNotIn(data_term, subject)
        for required_phrase in (
            "investigative documentary",
            "no text",
            "no letters",
            "no numbers",
            "no forms",
            "no stamps",
            "no tables",
            "no watermarks",
            "no pseudo-text",
        ):
            self.assertIn(required_phrase, prompt.casefold())

        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        generator = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "generate_cinematic_ai_video"
        )
        self.assertTrue(
            any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_cinematic_documentary_prompt"
                for node in ast.walk(generator)
            )
        )
        google_generator = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "generate_ai_shot"
        )
        self.assertTrue(
            any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_cinematic_documentary_prompt"
                for node in ast.walk(google_generator)
            )
        )

    def test_subtle_vignette_preserves_center_and_gently_shades_edges(self):
        namespace = _load_graphics_functions(
            "add_subtle_vignette",
            extra_globals={"BLACK": (0, 0, 0)},
        )
        image = Image.new("RGB", (200, 100), (240, 240, 240))

        result = namespace["add_subtle_vignette"](image)

        self.assertEqual(result.getpixel((100, 50)), (240, 240, 240))
        corner = result.getpixel((0, 0))[0]
        self.assertGreaterEqual(corner, 210)
        self.assertLess(corner, 240)

    def test_card_frames_show_full_layout_without_split_artifacts_at_start(self):
        namespace = _load_graphics_functions(
            "_ease_out",
            "_animated_graphic_frames",
            extra_globals={
                "ANIMATION_FRAMES": 96,
                "FPS": 24,
                "TARGET_W": 1920,
                "TARGET_H": 1080,
                "BLACK": (0, 0, 0),
            },
        )
        color = (40, 50, 60)
        image = Image.new("RGB", (1920, 1080), color)
        for animation_type in ("text", "comparison"):
            with self.subTest(animation_type=animation_type):
                first_frame = next(
                    namespace["_animated_graphic_frames"](image, animation_type)
                )
                self.assertEqual(first_frame.size, (1920, 1080))
                self.assertNotEqual(first_frame.getpixel((0, 0)), (0, 0, 0))
                self.assertEqual(
                    first_frame.getpixel((960, 10)),
                    first_frame.getpixel((959, 10)),
                )

    def test_title_banner_stays_inside_safe_frame_on_first_card_frame(self):
        namespace = _load_graphics_functions(
            "_normalize_ascii_text",
            "_clean_visual_text",
            "_text_width",
            "_wrap_text_to_width",
            "_fit_text_block",
            "_draw_fitted_text",
            "load_font",
            "draw_title_banner",
            "_ease_out",
            "_animated_graphic_frames",
            extra_globals={
                "W": 3840,
                "H": 2160,
                "TARGET_W": 1920,
                "TARGET_H": 1080,
                "FPS": 24,
                "ANIMATION_FRAMES": 96,
                "BLACK": (0, 0, 0),
                "WHITE": (240, 240, 240),
                "GOLD": (212, 175, 55),
                "GOLD_DARK": (139, 115, 35),
            },
        )
        image = Image.new("RGB", (3840, 2160), (0, 0, 0))
        namespace["draw_title_banner"](
            ImageDraw.Draw(image),
            (
                "A DOCUMENTED TRANSFER OF GENERATIONAL WEALTH THROUGH "
                "COMPLEX TAX AND TRUST STRUCTURES"
            ),
        )
        first_frame = next(
            namespace["_animated_graphic_frames"](image, "text")
        )
        bbox = first_frame.getbbox()
        self.assertIsNotNone(bbox)
        self.assertGreaterEqual(bbox[0], 100)
        self.assertLessEqual(bbox[2], 1820)


if __name__ == "__main__":
    unittest.main()
