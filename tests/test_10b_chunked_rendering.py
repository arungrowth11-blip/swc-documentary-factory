from contextlib import redirect_stdout
import io
import importlib.util
import json
import math
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "assembly_10b_chunks", ROOT / "scripts" / "10b_v6_final.py"
)
ASSEMBLY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ASSEMBLY)


class ChunkedRenderingTests(unittest.TestCase):
    def test_climax_pause_uses_silence_after_before_the_resolution(self):
        shots = [
            {"section": "act3", "duration": 3},
            {"section": "climax", "duration": 3, "silence_after": 2.0},
            {"section": "cta", "duration": 3},
        ]

        silence_start, silence_end = ASSEMBLY.climax_pause_window(
            shots, total_duration=90
        )

        self.assertEqual((silence_start, silence_end), (58.0, 60.0))

    def test_final_audio_graph_uses_requested_loudness_and_sidechain_ducking(self):
        base_graph = ASSEMBLY.build_final_audio_filter(
            total_duration=100,
            silence_start=50,
            silence_end=52,
            music_volume=0.2,
        )
        ducked_graph = ASSEMBLY.build_final_audio_filter(
            total_duration=100,
            silence_start=50,
            silence_end=52,
            music_volume=0.2,
            duck_music=True,
        )

        self.assertIn("loudnorm=I=-14:TP=-1.5:LRA=11", base_graph)
        self.assertIn("sidechaincompress=threshold=0.06:ratio=1.8", ducked_graph)
        self.assertIn("[voice_sidechain]", ducked_graph)
        self.assertIn(
            "volume=enable='between(t,50.000000,52.000000)':volume=0",
            base_graph,
        )
        self.assertIn(
            "apad=whole_dur=115.000000,atrim=duration=115.000000[a]",
            base_graph,
        )
        self.assertIn(
            "apad=whole_dur=115.000000,atrim=duration=115.000000[a]",
            ducked_graph,
        )

    def test_voice_only_audio_graph_pads_to_full_timeline_and_end_screen(self):
        graph = ASSEMBLY.build_voice_only_audio_filter(
            silence_start=50,
            silence_end=52,
            total_duration=100,
        )

        self.assertIn(
            "apad=whole_dur=115.000000,atrim=duration=115.000000[a]",
            graph,
        )

    def test_music_volume_is_normalized_to_target_when_outside_tolerance(self):
        output = io.StringIO()
        with redirect_stdout(output):
            normalized = ASSEMBLY.normalize_music_volume_to_target(0.30, -15)

        self.assertAlmostEqual(normalized, 10 ** (-15 / 20), places=6)
        self.assertIn("[10b-MUSIC-LEVEL]", output.getvalue())
        self.assertAlmostEqual(
            ASSEMBLY.normalize_music_volume_to_target(0.18, -15), 0.18
        )

    def test_sfx_gains_are_subtle_and_mixing_does_not_attenuate_voice(self):
        _, sfx_filter, _ = ASSEMBLY.sound_cue_filter(
            {"type": "whoosh", "start": 10, "duration": 1},
            input_index=3,
            cue_index=0,
            silence_start=50,
            silence_end=52,
        )
        audio_graph = ASSEMBLY.build_final_audio_filter(
            total_duration=100,
            silence_start=50,
            silence_end=52,
            music_volume=0.18,
            sfx_filters=[sfx_filter],
            sfx_count=1,
        )

        self.assertIn("volume=0.14", sfx_filter)
        self.assertIn("dropout_transition=3:normalize=0", audio_graph)
        self.assertIn("alimiter=limit=0.95", audio_graph)
        self.assertIn("loudnorm=I=-14:TP=-1.5:LRA=11", audio_graph)

    def test_sound_cues_outside_safe_timing_and_climax_window_are_skipped(self):
        cues = [
            {"type": "whoosh", "start": 4, "duration": 1},
            {"type": "impact", "start": 49, "duration": 1},
            {"type": "riser", "start": 39.5, "duration": 1},
            {"type": "impact", "start": -1, "duration": 1},
            {"type": "whoosh", "start": 8, "duration": 9},
        ]
        with redirect_stdout(io.StringIO()):
            resolved = ASSEMBLY.build_sound_design_cues(
                cues,
                sfx_timestamps={},
                act_boundaries={},
                climax_start=48,
                climax_end=50,
                total_duration=40,
            )

        self.assertEqual(resolved, [cues[0]])

    def test_factory_music_configs_are_within_the_validator_target(self):
        config_paths = sorted((ROOT / "factory").glob("config*.yaml"))
        self.assertTrue(config_paths)
        for config_path in config_paths:
            config_text = config_path.read_text(encoding="utf-8")
            volume_match = re.search(
                r"(?m)^\s+music_volume:\s*([0-9.]+)\s*$", config_text
            )
            target_match = re.search(
                r"(?m)^\s+music_target_db:\s*(-?[0-9.]+)\s*$", config_text
            )
            if not volume_match:
                continue
            volume = float(volume_match.group(1))
            target_db = float(target_match.group(1)) if target_match else -15
            actual_db = 20 * math.log10(volume)
            self.assertLessEqual(
                abs(actual_db - target_db),
                ASSEMBLY.MUSIC_LEVEL_TOLERANCE_DB,
                f"{config_path.name} music_volume is outside target range",
            )

    def test_lra_parser_reads_ffmpeg_loudnorm_json(self):
        output = 'noise {"input_i":"-14.0","input_lra":"3.40","output_lra":"11.00"}'

        self.assertEqual(ASSEMBLY.parse_lra_measurement(output), 3.4)

    def test_graphic_camera_motion_is_repeatable_and_varies_by_shot(self):
        first = ASSEMBLY.graphic_zoompan_filter("chart_001")
        repeated = ASSEMBLY.graphic_zoompan_filter("chart_001")
        second = ASSEMBLY.graphic_zoompan_filter("chart_002")

        self.assertEqual(first, repeated)
        self.assertNotEqual(first, second)
        self.assertIn("scale=1600:900:force_original_aspect_ratio=decrease", first)
        self.assertIn(
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black@0",
            first,
        )
        self.assertIn("zoompan=", first)
        self.assertIn("x='iw/2-(iw/zoom/2)'", first)
        self.assertIn("y='ih/2-(ih/zoom/2)'", first)
        self.assertIn("d=125:s=1920x1080:fps=24", first)
        for shot_id in (f"chart_{index:03d}" for index in range(1, 21)):
            filter_string = ASSEMBLY.graphic_zoompan_filter(shot_id)
            zoom = re.search(r"zoompan=z='([^']+)'", filter_string).group(1)
            max_zoom = (
                float(re.search(r",([0-9.]+)\)$", zoom).group(1))
                if zoom.startswith("min(")
                else float(zoom)
            )
            self.assertLessEqual(max_zoom, 1.2)

    def test_animated_overlays_are_not_zoomed_a_second_time(self):
        overlay_filter = ASSEMBLY.graphic_overlay_filter()

        self.assertNotIn("zoompan", overlay_filter)
        self.assertIn("scale=1600:900", overlay_filter)
        self.assertIn("pad=1920:1080", overlay_filter)
        self.assertIn("fps=24", overlay_filter)

    def test_base_video_padding_filter_uses_the_requested_duration(self):
        self.assertEqual(
            ASSEMBLY.pad_video_filter_to_duration("null", 161.459),
            "tpad=stop_mode=clone:stop_duration=161.459,null",
        )

    def test_concat_manifest_uses_absolute_paths_and_requires_existing_chunks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache_dir = root / "cache"
            manifest_dir = root / "run"
            cache_dir.mkdir()
            manifest_dir.mkdir()
            chunk_path = cache_dir / "chunk 1.mp4"
            chunk_path.write_bytes(b"validated chunk")
            manifest_path = manifest_dir / "video_concat.txt"

            ASSEMBLY.write_video_concat_manifest(manifest_path, [chunk_path])

            manifest_text = manifest_path.read_text(encoding="utf-8")
            self.assertEqual(
                manifest_text.strip(),
                f"file '{chunk_path.resolve().as_posix()}'",
            )
            with self.assertRaises(ValueError):
                ASSEMBLY.write_video_concat_manifest(
                    manifest_path, [cache_dir / "missing.mp4"]
                )

    def test_concat_preflight_validates_the_final_chunk_and_full_timeline(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            chunk_paths = [
                root / f"chunk_{index}.mp4" for index in range(1, 5)
            ]
            for chunk_path in chunk_paths:
                chunk_path.write_bytes(b"validated chunk")
            chunk_ranges = [
                (0.0, 160.0),
                (160.0, 320.0),
                (320.0, 484.4),
                (484.4, 512.9),
            ]
            durations = [160.0, 160.0, 164.4, 28.5]
            with patch.object(
                ASSEMBLY,
                "validate_video_chunk",
                side_effect=durations,
            ) as validate_chunk:
                validated_end = ASSEMBLY.validate_video_chunks_for_concat(
                    chunk_paths,
                    chunk_ranges,
                    512.9,
                    (1920, 1080),
                )

        self.assertAlmostEqual(validated_end, 512.9)
        self.assertEqual(validate_chunk.call_count, 4)
        self.assertEqual(validate_chunk.call_args_list[-1].args[0], chunk_paths[-1])
        self.assertAlmostEqual(validate_chunk.call_args_list[-1].args[1], 28.5)

    def test_end_screen_filter_pads_a_short_base_stream_to_the_timeline(self):
        graph = ASSEMBLY.build_end_screen_filter(
            512.9,
            image_input_index=1,
            base_video_duration=469.6,
        )

        self.assertIn("stop_duration=58.300000[vbase]", graph)
        self.assertIn("setpts=PTS-STARTPTS", graph)

    def test_end_screen_padding_includes_a_shortfall_in_the_base_timeline(self):
        graph = ASSEMBLY.build_end_screen_filter(
            512.9,
            image_input_index=1,
            base_video_duration=484.5,
        )

        self.assertIn("stop_duration=43.400000[vbase]", graph)

    def test_branded_fallback_pads_video_and_audio_to_the_full_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "video_with_voice.mp4"
            source.write_bytes(b"source")
            commands = []

            def render(command, output_path=None, timeout=3600):
                commands.append(list(command))
                Path(output_path).write_bytes(b"rendered")

            with (
                patch.object(ASSEMBLY, "package_dir", root),
                patch.dict("os.environ", {"SWC_PACKAGE_DIR": str(root)}),
                patch.object(ASSEMBLY, "duration", return_value=7.0),
                patch.object(
                    ASSEMBLY, "probe_video_stream_duration", return_value=5.0
                ),
                patch.object(ASSEMBLY, "video_dimensions", return_value=(320, 180)),
                patch.object(ASSEMBLY, "run_checked", side_effect=render),
                patch.object(ASSEMBLY, "validate_video_chunk", return_value=22.0),
                redirect_stdout(io.StringIO()),
            ):
                ASSEMBLY._ensure_final_copy()

            final_path = root / "SWC_FINAL_video.mp4"
            command = commands[0]
            filter_graph = command[command.index("-filter_complex") + 1]
            audio_filter = command[command.index("-af") + 1]
            duration_indices = [
                index for index, value in enumerate(command) if value == "-t"
            ]

            self.assertTrue(final_path.is_file())
            self.assertIn("stop_duration=17.000000[vbase]", filter_graph)
            self.assertIn(
                "apad=whole_dur=22.000000,atrim=duration=22.000000",
                audio_filter,
            )
            self.assertEqual(
                [command[index + 1] for index in duration_indices],
                ["17.000", "22.000"],
            )
            self.assertNotIn("-shortest", command)

    def test_chunk_cache_fingerprint_changes_with_input_media(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "base.mp4"
            video_path.write_bytes(b"first render input")
            render_settings = {
                "dimensions": [1920, 1080],
                "overlay_filter": ASSEMBLY.graphic_overlay_filter(),
            }
            first = ASSEMBLY.chunk_cache_fingerprint(
                video_path, [], [(0, 10)], render_settings
            )
            video_path.write_bytes(b"updated render input")
            second = ASSEMBLY.chunk_cache_fingerprint(
                video_path, [], [(0, 10)], render_settings
            )

        self.assertNotEqual(first, second)

    def test_chunk_validation_checks_container_codec_dimensions_and_duration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            chunk_path = Path(temp_dir) / "chunk.mp4"
            chunk_path.write_bytes(b"not empty")
            metadata = {
                "streams": [{
                    "codec_type": "video",
                    "codec_name": "h264",
                    "pix_fmt": "yuv420p",
                    "width": 1920,
                    "height": 1080,
                }],
                "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "10"},
            }
            with patch.object(
                ASSEMBLY, "run_checked", return_value=json.dumps(metadata)
            ):
                self.assertEqual(
                    ASSEMBLY.validate_video_chunk(
                        chunk_path, 10, expected_dimensions=(1920, 1080)
                    ),
                    10,
                )

            metadata["format"]["duration"] = "5"
            with patch.object(
                ASSEMBLY, "run_checked", return_value=json.dumps(metadata)
            ):
                with self.assertRaisesRegex(ValueError, "duration"):
                    ASSEMBLY.validate_video_chunk(chunk_path, 10)

    def test_overlay_failure_renders_validated_base_segment_to_exact_chunk_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            base_video = root / "video_with_voice.mp4"
            overlay = root / "graphic.mp4"
            chunk_path = root / "cache" / "chunk_2_161.mp4"
            base_video.write_bytes(b"base")
            overlay.write_bytes(b"overlay")
            commands = []
            timeouts = []

            def overlay_render(command, output_path, timeout):
                raise RuntimeError("overlay decode failed")

            def fallback_render(command, output_path, timeout):
                commands.append(list(command))
                timeouts.append(timeout)
                Path(output_path).write_bytes(b"rendered")

            with (
                patch.object(ASSEMBLY, "CHUNK_RETRY_COUNT", 0),
                patch.object(ASSEMBLY, "run_final_render", side_effect=overlay_render),
                patch.object(ASSEMBLY, "run_checked", side_effect=fallback_render),
                patch.object(ASSEMBLY, "validate_video_chunk", return_value=161.0),
            ):
                result = ASSEMBLY.render_video_chunk_with_fallback(
                    [
                        "ffmpeg", "-i", str(base_video), "-i", str(overlay),
                        "-filter_complex", "[v]", str(chunk_path),
                    ],
                    chunk_path,
                    base_video,
                    0,
                    161,
                    "null",
                    (1920, 1080),
                )

            self.assertEqual(result, chunk_path)
            self.assertTrue(chunk_path.is_file())
            self.assertEqual(len(commands), 1)
            fallback_command = commands[0]
            self.assertIn(str(base_video), fallback_command)
            self.assertIn("-map", fallback_command)
            self.assertIn("0:v:0", fallback_command)
            self.assertIn("-an", fallback_command)
            self.assertNotIn("-filter_complex", fallback_command)
            self.assertIn("-c:v", fallback_command)
            self.assertIn("libx264", fallback_command)
            self.assertIn("-preset", fallback_command)
            self.assertIn("veryfast", fallback_command)
            self.assertIn("-pix_fmt", fallback_command)
            self.assertIn("yuv420p", fallback_command)
            self.assertIn(
                "tpad=stop_mode=clone:stop_duration=161.000,null",
                fallback_command,
            )
            self.assertLess(
                fallback_command.index("-ss"), fallback_command.index("-i")
            )
            self.assertLess(
                fallback_command.index("-i"), fallback_command.index("-t")
            )
            self.assertLess(
                fallback_command.index("-t"), fallback_command.index("-c:v")
            )
            self.assertEqual(timeouts, [ASSEMBLY.BASE_FALLBACK_TIMEOUT_SECONDS])

    def test_base_fallback_pads_a_short_video_stream_to_target_duration(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and ffprobe are required for this regression")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "short_source.mp4"
            fallback = root / "chunk.mp4"
            generated = subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=5",
                    "-f", "lavfi", "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=48000",
                    "-t", "7", "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k",
                    str(source),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(generated.returncode, 0, generated.stderr)
            container_duration = ASSEMBLY.duration(source)
            target_duration = container_duration - 3
            video_stream_duration = ASSEMBLY.probe_video_stream_duration(source)
            self.assertAlmostEqual(video_stream_duration, 5.0, delta=0.1)
            self.assertGreater(container_duration, video_stream_duration + 1.8)
            self.assertGreater(target_duration, video_stream_duration - 3 + 1.8)

            with redirect_stdout(io.StringIO()):
                result = ASSEMBLY.render_base_chunk_fallback(
                    source,
                    fallback,
                    3,
                    container_duration,
                    "null",
                    (320, 180),
                )
            actual_duration = ASSEMBLY.validate_video_chunk(
                result, target_duration, expected_dimensions=(320, 180)
            )

            self.assertAlmostEqual(actual_duration, target_duration, delta=0.1)

    def test_final_mux_pads_short_audio_through_the_full_end_screen(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and ffprobe are required for this regression")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "short_audio_source.mp4"
            end_screen = ASSEMBLY.create_branded_end_screen(
                root / "end_screen.png", 320, 180
            )
            output = root / "final.mp4"
            generated = subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=5",
                    "-f", "lavfi", "-i", "sine=frequency=1000:duration=3",
                    "-map", "0:v:0", "-map", "1:a:0", "-t", "7",
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k",
                    str(source),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(generated.returncode, 0, generated.stderr)

            total_duration = 7.0
            expected_duration = total_duration + ASSEMBLY.END_SCREEN_SECONDS
            video_filter = ASSEMBLY.build_end_screen_filter(
                total_duration,
                image_input_index=2,
                base_video_duration=ASSEMBLY.probe_video_stream_duration(source),
            )
            audio_filter = ASSEMBLY.build_voice_only_audio_filter(
                silence_start=1,
                silence_end=2,
                total_duration=total_duration,
            )
            command = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(source), "-i", str(source),
                "-loop", "1", "-framerate", "24", "-t", "17",
                "-i", str(end_screen),
                *ASSEMBLY.filter_complex_args([video_filter, audio_filter]),
                "-map", "[v]", "-map", "[a]",
                "-t", f"{expected_duration:.3f}",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "25",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k",
                str(output),
            ]
            rendered = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(rendered.returncode, 0, rendered.stderr)

            container_duration, video_duration, audio_duration = (
                ASSEMBLY.validate_final_output(
                    output,
                    expected_duration,
                    (320, 180),
                )
            )

        self.assertAlmostEqual(container_duration, expected_duration, delta=0.5)
        self.assertAlmostEqual(video_duration, expected_duration, delta=0.5)
        self.assertAlmostEqual(audio_duration, expected_duration, delta=0.5)

    def test_chunk_render_retries_with_a_clean_partial_output(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            base_video = root / "video_with_voice.mp4"
            overlay = root / "graphic.mp4"
            chunk_path = root / "cache" / "chunk_1_10.mp4"
            base_video.write_bytes(b"base")
            overlay.write_bytes(b"overlay")
            attempts = []

            def render(command, output_path, timeout):
                attempts.append(Path(output_path))
                if len(attempts) == 1:
                    raise RuntimeError("transient encoder failure")
                Path(output_path).write_bytes(b"rendered")

            with (
                patch.object(ASSEMBLY, "CHUNK_RETRY_COUNT", 1),
                patch.object(ASSEMBLY, "run_final_render", side_effect=render),
                patch.object(ASSEMBLY, "validate_video_chunk", return_value=10.0),
            ):
                result = ASSEMBLY.render_video_chunk_with_fallback(
                    [
                        "ffmpeg", "-i", str(base_video), "-i", str(overlay),
                        "-filter_complex", "[v]", str(chunk_path),
                    ],
                    chunk_path,
                    base_video,
                    0,
                    10,
                    "null",
                    (1920, 1080),
                )

            self.assertEqual(result, chunk_path)
            self.assertEqual(len(attempts), 2)
            self.assertNotEqual(attempts[0], attempts[1])
            self.assertTrue(chunk_path.is_file())

    def test_concat_reencodes_only_when_stream_copy_validation_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "video_concat.txt"
            output_path = Path(temp_dir) / "video_concatenated.mp4"
            manifest_path.write_text("file 'chunk.mp4'\n", encoding="utf-8")
            encoder_options = [
                "-c:v", "libx264", "-preset", "superfast",
                "-crf", "22", "-pix_fmt", "yuv420p",
            ]
            with (
                patch.object(ASSEMBLY, "run_checked", return_value="copied") as run_checked,
                patch.object(
                    ASSEMBLY,
                    "validate_video_chunk",
                    side_effect=[ValueError("stream parameters differ"), 10.0],
                ) as validate_chunk,
                patch.object(
                    ASSEMBLY, "selected_video_encoder", return_value=encoder_options
                ),
                patch.object(ASSEMBLY, "run_final_render", return_value="encoded") as render,
            ):
                result = ASSEMBLY.concatenate_video_chunks(
                    manifest_path, output_path, 10, (1920, 1080)
                )

            self.assertEqual(result, output_path)
            self.assertIn("-c:v", run_checked.call_args.args[0])
            self.assertIn("copy", run_checked.call_args.args[0])
            self.assertEqual(validate_chunk.call_count, 2)
            self.assertEqual(render.call_count, 1)
            encode_command = render.call_args.args[0]
            self.assertIn("-preset", encode_command)
            self.assertIn("superfast", encode_command)
            self.assertNotIn("copy", encode_command)

    def test_chunks_at_act_boundaries_and_caps_oversized_acts(self):
        shots = (
            [{"section": "act1", "duration": 1}] * 25
            + [{"section": "act2", "duration": 1}] * 2
            + [{"section": "act3", "duration": 1}] * 3
            + [{"section": "climax", "duration": 1}]
            + [{"section": "cta", "duration": 1}]
        )

        chunks = ASSEMBLY.build_render_chunks(shots, total_duration=32)

        self.assertEqual(
            chunks,
            [(0.0, 20.0), (20.0, 25.0), (25.0, 27.0), (27.0, 32)],
        )

    def test_missing_act_labels_fall_back_to_twenty_shot_chunks(self):
        shots = [{"duration": 2}] * 45

        chunks = ASSEMBLY.build_render_chunks(shots, total_duration=90)

        self.assertEqual(
            chunks,
            [(0.0, 40.0), (40.0, 80.0), (80.0, 90)],
        )

    def test_zero_duration_shots_do_not_create_empty_chunks(self):
        shots = [
            {"section": "act1", "duration": 0},
            {"section": "act1", "duration": 4},
            {"section": "act2", "duration": 0},
            {"section": "act2", "duration": 6},
        ]

        chunks = ASSEMBLY.build_render_chunks(shots, total_duration=100)

        self.assertEqual(chunks, [(0.0, 40.0), (40.0, 100)])


if __name__ == "__main__":
    unittest.main()
