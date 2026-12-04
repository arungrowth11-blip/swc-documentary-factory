import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "assembly_10b", ROOT / "scripts" / "10b_v6_final.py"
)
ASSEMBLY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ASSEMBLY)


class FinalRenderFallbackTests(unittest.TestCase):
    def test_nvenc_failure_retries_with_configured_libx264_options(self):
        nvenc_command = [
            "ffmpeg", "-y", "-c:v", "h264_nvenc", "-preset", "p1", "-tune",
            "hq", "-b:v", "8M", "-pix_fmt", "yuv420p", "-movflags",
            "+faststart", "-c:a", "aac",
        ]
        with (
            patch.object(ASSEMBLY, "_is_weak_gpu", return_value=False),
            patch.object(ASSEMBLY, "NVENC_DISABLED", False),
            patch.object(
                ASSEMBLY,
                "run_checked",
                side_effect=[RuntimeError("NVENC unavailable"), "rendered"],
            ) as run_checked,
        ):
            result = ASSEMBLY.run_final_render(nvenc_command, Path("final.mp4"), timeout=60)

        self.assertEqual(result, "rendered")
        self.assertEqual(run_checked.call_count, 2)
        fallback_command = run_checked.call_args_list[1].args[0]
        self.assertEqual(
            fallback_command[
                fallback_command.index("-c:v"):fallback_command.index("-movflags")
            ],
            [
                "-c:v", "libx264", "-preset", "superfast", "-crf", "22",
                "-threads", "0", "-x264-params", "ref=2:bframes=0:8x8dct=1",
                "-pix_fmt", "yuv420p",
            ],
        )
        self.assertEqual(
            fallback_command[
                fallback_command.index("-movflags"):
                fallback_command.index("-c:a")
            ],
            ["-movflags", "+faststart"],
        )

    def test_run_checked_sets_cuda_visible_device(self):
        completed = ASSEMBLY.subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=0, stdout="", stderr=""
        )
        with patch.object(ASSEMBLY.subprocess, "run", return_value=completed) as run:
            ASSEMBLY.run_checked(["ffmpeg", "-version"])

        self.assertEqual(run.call_args.kwargs["env"]["CUDA_VISIBLE_DEVICES"], "0")
