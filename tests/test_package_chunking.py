import importlib.util
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "swc_script_generator", ROOT / "scripts" / "01_generate_script.py"
)
SCRIPT_GENERATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SCRIPT_GENERATOR)


def _chunk_response(chunk_index, first, last):
    shots = []
    for number in range(first, last + 1):
        if chunk_index == 0 and number == first:
            section = "hook"
        elif chunk_index == 0:
            section = "act1"
        elif chunk_index == 1:
            section = "act2"
        elif chunk_index == 2 and number < last:
            section = "act3"
        elif chunk_index == 2:
            section = "climax"
        else:
            section = "cta"
        shot = {
            "shot_id": f"{number:02d}_Test_Shot",
            "section": section,
            "duration": 7.5,
            "visual_adds": "Provides a specific visual point beyond the narration.",
            "visual_metaphor": f"a gold key turning in a lock for shot {number}",
        }
        if chunk_index == 2 and number == last:
            shot["silence_after"] = 2.0
        if chunk_index == 0 and number <= 5:
            shot["hook_role"] = {
                1: "contradiction",
                2: "stakes",
                3: "promise",
                4: "continuation",
                5: "continuation",
            }[number]
        if chunk_index == 3 and number == first:
            shot["source"] = "graphic"
            shot["graphic_type"] = "source_card"
        shots.append(shot)

    response = {"shotlist": shots}
    if chunk_index == 3:
        response.update({
            "titles": ["Title 1", "Title 2", "Title 3"],
            "seo": {"tags": [], "hashtags": [], "chapters": []},
            "thumbnail": {"text_overlay": "TEST"},
            "music": {"act1": "a", "act2": "b", "act3": "c", "climax": "d"},
            "cta": {"text": "Subscribe"},
        })
    return response


class PackageChunkingTests(unittest.TestCase):
    def test_hook_validator_rejects_more_than_sixty_words(self):
        output = StringIO()
        with redirect_stdout(output):
            valid, reasons = SCRIPT_GENERATOR.validate_hook("evidence " * 61)

        self.assertFalse(valid, "Hook >60 words must now fail strict validation")
        self.assertTrue(
            any("word" in reason.lower() or "60" in reason for reason in reasons),
            f"Expected word-count reason in {reasons}",
        )

    def test_visual_metaphor_gate_checks_coverage_and_hook_roles(self):
        roles = ("contradiction", "stakes", "promise", "continuation", "continuation")
        shots = [
            {
                "section": "hook",
                "hook_role": role,
                "visual_metaphor": f"a brass key turning inside a vault for beat {index}",
            }
            for index, role in enumerate(roles)
        ]
        shots.extend({"visual_metaphor": "a filing cabinet opening"} for _ in range(5))

        self.assertEqual(
            SCRIPT_GENERATOR.validate_visual_metaphor_package(
                {"shotlist": shots}, hook_text="A concise hook."
            ),
            [],
        )

        for shot in shots[5:]:
            shot.pop("visual_metaphor")
        issues = SCRIPT_GENERATOR.validate_visual_metaphor_package(
            {"shotlist": shots}, hook_text="A concise hook."
        )
        self.assertTrue(any("Only 50%" in issue for issue in issues))

        shots[2]["hook_role"] = "stakes"
        issues = SCRIPT_GENERATOR.validate_visual_metaphor_package(
            {"shotlist": shots}, hook_text="A concise hook."
        )
        self.assertTrue(any("Shot 3 must have hook_role 'promise'" in issue for issue in issues))

    def test_pixabay_query_prefers_visual_metaphor(self):
        shots = [{
            "source": "pixabay",
            "visual_metaphor": "a vault door closing slowly",
            "search_query_pixabay": "generic narration keywords",
        }]

        SCRIPT_GENERATOR.normalize_pixabay_search_queries(shots)

        self.assertEqual(shots[0]["search_query_pixabay"], "a vault door closing slowly")

    def test_final_act_three_shot_is_a_climax_with_two_second_silence(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            return _chunk_response(chunk_index, first, last)

        package, retries, _target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 700, {"truth_ledger": []}, provider
        )

        climax_shots = [
            shot for shot in package["shotlist"] if shot.get("section") == "climax"
        ]
        self.assertEqual(retries, 0)
        self.assertEqual(len(climax_shots), 1)
        self.assertEqual(climax_shots[0]["silence_after"], 2.0)

    def test_section_hallucinations_are_corrected_without_retrying(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index < 3:
                for shot in response["shotlist"]:
                    shot["section"] = "hallucinated"
            return response

        output = StringIO()
        with redirect_stdout(output):
            package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
                "word " * 700, {"truth_ledger": []}, provider
            )

        sections = [shot["section"] for shot in package["shotlist"]]
        self.assertEqual(target_shots, 40)
        self.assertEqual(retries, 0)
        self.assertEqual(sections[:10], ["hook"] * 5 + ["act1"] * 5)
        self.assertEqual(sections[10:24], ["act2"] * 14)
        self.assertEqual(sections[24:34], ["act3"] * 10)
        self.assertIn("[SECTION-AUTOFIX] Corrected 01_Test_Shot section to hook",
                      output.getvalue())

    def test_missing_visual_adds_retries_the_package_chunk(self):
        calls = []

        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            calls.append(pass_name)
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 0 and "attempt 1" in pass_name:
                response["shotlist"][0].pop("visual_adds")
            return response

        output = StringIO()
        with redirect_stdout(output):
            package, retries, _target_shots = SCRIPT_GENERATOR.generate_package_chunks(
                "word " * 100, {"truth_ledger": []}, provider
            )

        self.assertEqual(retries, 1)
        self.assertEqual(len(calls), 5)
        self.assertTrue(all(shot.get("visual_adds") for shot in package["shotlist"]))
        self.assertIn("visual_adds validation failed", output.getvalue())

    def test_graphic_metadata_is_removed_from_non_graphic_sources(self):
        shots = [
            {
                "source": "pixabay",
                "graphic_type": "concept",
                "visual_spec": {"text": "STOCK CLIP"},
            },
            {
                "source": "ai",
                "graphic_type": "concept",
                "visual_spec": {"text": "AI CLIP"},
            },
            {"source": "graphic", "graphic_type": "document"},
        ]

        SCRIPT_GENERATOR._normalize_graphic_shots(shots)

        self.assertNotIn("graphic_type", shots[0])
        self.assertNotIn("visual_spec", shots[0])
        self.assertNotIn("graphic_type", shots[1])
        self.assertNotIn("visual_spec", shots[1])
        self.assertEqual(shots[2]["graphic_type"], "document")

    def test_merges_four_ranges_and_passes_prior_context(self):
        calls = []

        def provider(system_prompt, user_prompt, pass_name):
            calls.append((user_prompt, pass_name))
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            return _chunk_response(
                chunk_index, int(match.group(2)), int(match.group(3))
            )

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 700, {"truth_ledger": []}, provider
        )

        self.assertEqual(target_shots, 40)
        self.assertEqual(len(package["shotlist"]), 40)
        self.assertEqual([shot["shot_id"] for shot in package["shotlist"]],
                         [f"{number:02d}_Test_Shot" for number in range(1, 41)])
        self.assertEqual(retries, 0)
        self.assertEqual(len(calls), 4)
        self.assertEqual(
            [re.search(r"shots (\d+-\d+)", call[1]).group(1) for call in calls],
            ["1-10", "11-24", "25-37", "38-40"],
        )
        self.assertIn("Total target shots: 40", calls[0][0])
        self.assertIn("01_Test_Shot", calls[1][0])
        self.assertIn("25_Test_Shot", calls[3][0])
        self.assertEqual(package["titles"], ["Title 1", "Title 2", "Title 3"])

    def test_retries_only_the_failed_chunk(self):
        calls = []
        prompts = []
        chunk_attempts = {}

        def provider(system_prompt, user_prompt, pass_name):
            calls.append(pass_name)
            prompts.append(user_prompt)
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            chunk_attempts[chunk_index] = chunk_attempts.get(chunk_index, 0) + 1
            if chunk_index == 1 and chunk_attempts[chunk_index] == 1:
                return None
            return _chunk_response(
                chunk_index, int(match.group(2)), int(match.group(3))
            )

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 700, {"truth_ledger": []}, provider
        )

        self.assertEqual(target_shots, 40)
        self.assertEqual(retries, 1)
        self.assertEqual(len(package["shotlist"]), 40)
        self.assertEqual(chunk_attempts, {0: 1, 1: 2, 2: 1, 3: 1})
        self.assertIn("chunk 2/4 shots 11-24 attempt 2", calls[2])
        self.assertIn(
            "[RETRY 1] YOU MUST FOLLOW THE SECTION RULES AND CHART DATA SCHEMA "
            "EXACTLY.",
            prompts[2],
        )

    def test_exhausted_chunk_raises_instead_of_filling_shots(self):
        calls = []

        def provider(system_prompt, user_prompt, pass_name):
            calls.append(pass_name)
            return None

        with self.assertRaises(RuntimeError) as context:
            SCRIPT_GENERATOR.generate_package_chunks(
                "Approved narration", {"truth_ledger": []}, provider
            )
        self.assertEqual(
            str(context.exception),
            "PASS 2 chunk 1/4 shots 1-5 failed for shots 1-5 after 3 retries: "
            "provider returned no JSON object",
        )
        self.assertEqual(len(calls), 3)
        self.assertTrue(all("chunk 1/4" in name for name in calls))

    def test_chunk_four_failure_recovers_with_three_cta_shots(self):
        calls = []

        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            calls.append(pass_name)
            if chunk_index == 3:
                return None
            return _chunk_response(chunk_index, first, last)

        package, _retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "First closing sentence. The evidence changes the story.",
            {"truth_ledger": [{
                "source_id": "SRC-1",
                "claim": "The source supports the closing claim.",
                "source": "Sample Research, 2024",
            }]},
            provider,
        )

        self.assertEqual(target_shots, 20)
        self.assertEqual(len(calls), 6)
        self.assertEqual(len(package["shotlist"]), 20)
        cta_shots = [shot for shot in package["shotlist"] if shot.get("section") == "cta"]
        self.assertEqual(len(cta_shots), 3)
        self.assertEqual(cta_shots[0]["narration"], "The evidence changes the story.")
        self.assertEqual(cta_shots[1]["graphic_type"], "source_card")
        self.assertIn("Subscribe", cta_shots[2]["narration"])

    def test_chart_repair_fills_metadata_before_downgrade(self):
        shot = {
            "shot_id": "01_Rate_Comparison",
            "source": "graphic",
            "graphic_type": "bar_chart",
            "narration": "Workers paid ten percent and executives paid twenty percent.",
            "chart_data": {
                "labels": ["Workers", "Executives"],
                "values": [10, 20],
                "unit": "%",
                "source_id": "SRC-1",
            },
        }
        ledger = [{
            "source_id": "SRC-1",
            "claim": "Workers paid 10 percent; executives paid 20 percent.",
            "source": "Sample Research, 2024",
        }]

        repaired, repairs, unrepaired = SCRIPT_GENERATOR.repair_package(
            {"shotlist": [shot]}, ledger, shot["narration"]
        )
        repaired_shot = repaired["shotlist"][0]

        self.assertEqual(repaired_shot["graphic_type"], "bar_chart")
        self.assertEqual(repaired_shot["chart_data"]["denominator"], "(see source)")
        self.assertEqual(repaired_shot["chart_data"]["date_range"], "2024")
        self.assertIn("Workers and Executives", repaired_shot["chart_data"]["title_question"])
        self.assertTrue(any("[L1-FILL]" in repair for repair in repairs))
        self.assertEqual(unrepaired, [])

    def test_short_responses_retry_with_stronger_chunk_prompt(self):
        prompts = []
        attempts = 0

        def provider(system_prompt, user_prompt, pass_name):
            nonlocal attempts
            prompts.append(user_prompt)
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            if chunk_index == 0:
                attempts += 1
                if attempts == 1:
                    return _chunk_response(chunk_index, first, last - 1)
            return _chunk_response(chunk_index, first, last)

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 700, {"truth_ledger": []}, provider
        )

        self.assertEqual(target_shots, 40)
        self.assertEqual(len(package["shotlist"]), 40)
        self.assertEqual(retries, 1)
        self.assertIn("STRICT RETRY", prompts[1])
        self.assertIn("exactly 10 shots numbered 1 to 10", prompts[1])

    def test_chunk_count_scales_to_the_script_word_count(self):
        for word_count, expected_target, expected_ranges in (
            (100, 20, ["1-5", "6-12", "13-17", "18-20"]),
            (1400, 80, ["1-20", "21-48", "49-77", "78-80"]),
        ):
            calls = []

            def provider(system_prompt, user_prompt, pass_name):
                calls.append(pass_name)
                match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
                return _chunk_response(
                    int(match.group(1)) - 1,
                    int(match.group(2)),
                    int(match.group(3)),
                )

            package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
                "word " * word_count, {"truth_ledger": []}, provider
            )

            self.assertEqual(target_shots, expected_target)
            self.assertEqual(len(package["shotlist"]), expected_target)
            self.assertEqual(retries, 0)
            self.assertEqual(
                [re.search(r"shots (\d+-\d+)", call).group(1) for call in calls],
                expected_ranges,
            )

    def test_cta_chunk_corrects_invalid_sections_before_validation(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 3:
                for shot in response["shotlist"]:
                    shot["section"] = "ending"
                response["shotlist"][-2]["section"] = "climax"
            return response

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 700, {"truth_ledger": []}, provider
        )

        cta_shots = package["shotlist"][-6:]
        self.assertEqual(target_shots, 40)
        self.assertEqual(retries, 0)
        self.assertEqual(
            [shot["section"] for shot in cta_shots],
            ["act3", "act3", "climax", "cta", "cta", "cta"],
        )
        self.assertEqual(
            sum(shot["section"] == "cta" for shot in cta_shots), 3
        )
        self.assertEqual(sum(shot["duration"] for shot in cta_shots[-3:]), 18)

    def test_climax_shot_precedes_exact_cta_chunk(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 3:
                response["shotlist"][0]["section"] = "climax"
                response["shotlist"][1]["section"] = "act3"
            return response

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 700, {"truth_ledger": []}, provider
        )

        cta_shots = package["shotlist"][-6:]
        self.assertEqual(target_shots, 40)
        self.assertEqual(retries, 0)
        self.assertEqual(
            [shot["section"] for shot in cta_shots],
            ["act3", "act3", "climax", "cta", "cta", "cta"],
        )

    def test_cta_correction_preserves_minimum_for_short_final_chunk(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 3:
                for shot in response["shotlist"]:
                    shot["section"] = "ending"
                response["shotlist"][-2]["section"] = "climax"
            return response

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "Approved narration", {"truth_ledger": []}, provider
        )

        cta_shots = package["shotlist"][-3:]
        self.assertEqual(target_shots, 20)
        self.assertEqual(retries, 0)
        self.assertEqual(
            [shot["section"] for shot in cta_shots],
            ["cta", "cta", "cta"],
        )

    def test_merge_normalizes_graphic_descriptions_and_validated_chart_data(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 0:
                chart = response["shotlist"][0]
                chart.update({
                    "source": "graphic",
                    "graphic_type": "chart",
                    "graphic_description": "",
                    "visual_metaphor": "Verified values visual",
                    "chart_data": {
                        "labels": ["Workers", "Executives"],
                        "values": [10, 20],
                        "unit": "%",
                        "source_id": "SRC-1",
                        "source": "Sample Tax Study, 2024",
                        "denominator": "federal taxes / income",
                        "date_range": "2020-2024",
                        "title_question": "How do worker and executive tax rates compare?",
                    },
                })
                missing_type = response["shotlist"][3]
                missing_type.update({
                    "source": "graphic",
                    "visual_metaphor": "Graphic without a type",
                })
            return response

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 100,
            {"truth_ledger": [{
                "source_id": "SRC-1",
                "source": "Sample Tax Study, 2024",
                "claim": "Worker rate 10 percent; executive rate 20 percent.",
            }]},
            provider,
        )

        shots = package["shotlist"]
        self.assertEqual(target_shots, 20)
        self.assertEqual(retries, 0)
        self.assertIn(shots[0]["graphic_type"], ["bar_chart", "document"])
        self.assertEqual(shots[0]["graphic_description"], "Verified values visual")
        self.assertEqual(shots[0]["data"], [
            {"label": "Workers", "value": 10},
            {"label": "Executives", "value": 20},
        ])
        self.assertEqual(shots[0]["unit"], "%")
        self.assertEqual(shots[0]["data_source"], "SRC-1")
        self.assertEqual(shots[3]["graphic_description"], "Graphic without a type")

    def test_pass_two_repairs_incomplete_chart_data(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 0:
                response["shotlist"][0].update({
                    "source": "graphic",
                    "graphic_type": "chart",
                    "chart_data": {
                        "labels": ["Workers", "Executives"],
                        "values": [10],
                        "unit": "%",
                        "source_id": "SRC-1",
                    },
                })
            return response

        package, _retries, _target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 100,
            {"truth_ledger": [{"source_id": "SRC-1"}]},
            provider,
        )
        shots = package["shotlist"]
        self.assertIn(shots[0]["graphic_type"], ["bar_chart", "document"])
        self.assertNotEqual(shots[0]["graphic_type"], "chart")

    def test_chart_data_source_id_must_match_truth_ledger(self):
        errors = SCRIPT_GENERATOR._validate_chart_data_shots(
            [{
                "shot_id": "01_Chart",
                "source": "graphic",
                "graphic_type": "chart",
                "chart_data": {
                    "labels": ["A", "B"],
                    "values": [1, 2],
                    "unit": "$B",
                    "source_id": "SRC-2",
                    "source": "Sample Tax Study, 2024",
                    "denominator": "federal taxes / income",
                    "date_range": "2020-2024",
                    "title_question": "How do group tax amounts compare?",
                },
            }],
            [{"source_id": "SRC-1", "source": "Sample Tax Study, 2024"}],
        )

        self.assertIn(
            "01_Chart: chart_data.source_id must match a source_id in the truth ledger.",
            errors,
        )

    def test_chart_data_requires_complete_comparison_metadata(self):
        errors = SCRIPT_GENERATOR._validate_chart_data_shots(
            [{
                "shot_id": "01_Chart",
                "source": "graphic",
                "graphic_type": "chart",
                "chart_data": {
                    "labels": ["Top 25 households", "Typical households"],
                    "values": [3.4, 1.2],
                    "unit": "%",
                    "source_id": "SRC-1",
                    "source": "IRS Form 706, 2019",
                    "denominator": "",
                    "date_range": "",
                    "title_question": "What happened?",
                },
            }],
            [{
                "source_id": "SRC-1",
                "source": "IRS Form 706, 2023",
            }],
        )

        self.assertTrue(any("denominator" in error for error in errors), errors)
        self.assertTrue(any("date_range" in error for error in errors), errors)
        self.assertTrue(any("chart_data.source must match" in error for error in errors), errors)
        self.assertTrue(any("title_question" in error for error in errors), errors)

    def test_chart_data_rejects_equal_and_unlabeled_zero_values(self):
        shot = {
            "shot_id": "01_Chart",
            "source": "graphic",
            "graphic_type": "chart",
            "chart_data": {
                "labels": ["Workers", "Executives"],
                "values": [0, 0],
                "unit": "%",
                "source_id": "SRC-1",
                "source": "Sample Tax Study, 2024",
                "denominator": "federal taxes / income",
                "date_range": "2020-2024",
                "title_question": "How do worker and executive tax rates compare?",
            },
        }
        ledger = [{
            "source_id": "SRC-1",
            "source": "Sample Tax Study, 2024",
        }]

        errors = SCRIPT_GENERATOR._validate_chart_data_shots([shot], ledger)

        self.assertTrue(any("must differ" in error for error in errors), errors)
        self.assertTrue(any("zero requires a label" in error for error in errors), errors)

        shot["chart_data"].update({
            "labels": ["Zero liability", "Positive rates"],
            "values": [0, 2],
            "title_question": "How do zero liability and positive rates compare?",
        })
        valid_zero_errors = SCRIPT_GENERATOR._validate_chart_data_shots([shot], ledger)
        self.assertEqual(valid_zero_errors, [])

    def test_narration_percentage_mismatch_with_chart_is_critical(self):
        script = (
            "Workers paid under one percent, while executives paid two percent."
        )
        package = {
            "truth_ledger": [{
                "source_id": "SRC-1",
                "source": "Sample Tax Study, 2024",
                "claim": "Workers paid 3.4 percent; executives paid 2 percent.",
            }],
            "shotlist": [{
                "shot_id": "01_Tax_Rates",
                "source": "graphic",
                "graphic_type": "chart",
                "chart_data": {
                    "labels": ["Workers", "Executives"],
                    "values": [3.4, 2],
                    "unit": "%",
                    "source_id": "SRC-1",
                    "source": "Sample Tax Study, 2024",
                    "denominator": "federal taxes / income",
                    "date_range": "2020-2024",
                    "title_question": "How do worker and executive tax rates compare?",
                },
            }],
        }

        issues = SCRIPT_GENERATOR.validate_numerical_consistency(script, package)

        self.assertTrue(
            any(
                severity == "CRITICAL"
                and "chart 01_Tax_Rates shows 3.4 %" in contradiction
                for _claim, contradiction, severity in issues
            ),
            issues,
        )

    def test_merge_normalizes_motion_metadata_and_syncs_fields(self):
        def provider(system_prompt, user_prompt, pass_name):
            match = re.search(r"chunk (\d+)/4 shots (\d+)-(\d+)", pass_name)
            chunk_index = int(match.group(1)) - 1
            first, last = int(match.group(2)), int(match.group(3))
            response = _chunk_response(chunk_index, first, last)
            if chunk_index == 0:
                response["shotlist"][0]["camera_movement"] = "fast but slow push"
                response["shotlist"][1]["camera_movement"] = "invalid"
                response["shotlist"][1]["motion"] = "Gentle tilt"
                response["shotlist"][2]["camera_movement"] = "static"
                response["shotlist"][2]["motion"] = "none"
            return response

        package, retries, target_shots = SCRIPT_GENERATOR.generate_package_chunks(
            "word " * 100, {"truth_ledger": []}, provider
        )

        shots = package["shotlist"]
        self.assertEqual(target_shots, 20)
        self.assertEqual(retries, 0)
        self.assertEqual(shots[0]["camera_movement"], "slow push in")
        self.assertEqual(shots[1]["camera_movement"], "gentle tilt")
        self.assertEqual(shots[2]["camera_movement"], "slow pan right")
        for shot in shots:
            movement = shot["camera_movement"]
            self.assertEqual(shot["motion"], movement)
            self.assertTrue(any(keyword in movement for keyword in ("slow", "gentle", "subtle")))
            self.assertFalse(any(keyword in movement for keyword in ("fast", "whip", "static", "none")))


class ThumbnailFallbackTests(unittest.TestCase):
    def test_overlay_is_derived_from_title_and_saved(self):
        package = {
            "titles": ["The $35 Trillion Debt Bomb"],
            "thumbnail": {"text_overlay": "TAX: $0"},
            "shotlist": [],
        }
        package, fixes = SCRIPT_GENERATOR.apply_fallbacks(package)

        self.assertEqual(package["thumbnail"]["text_overlay"], "35 TRILLION DEBT")
        self.assertTrue(any("derived from title" in fix for fix in fixes))
        with tempfile.TemporaryDirectory() as temporary:
            SCRIPT_GENERATOR.save_package(
                {}, {"hook": "", "full_text": ""}, package, Path(temporary), {}
            )
            saved_package = json.loads(
                (Path(temporary) / "documentary_package.json").read_text(
                    encoding="utf-8"
                )
            )
        self.assertEqual(
            saved_package["thumbnail"]["text_overlay"], "35 TRILLION DEBT"
        )


if __name__ == "__main__":
    unittest.main()
