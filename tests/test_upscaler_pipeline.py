"""Tests for the Automated 4K AI Video Upscaling Pipeline, Quality Modes, and H3 Memory Optimization."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import hardware as HW  # type: ignore[import-not-found]
import policy as P  # type: ignore[import-not-found]
import upscaler as UP  # type: ignore[import-not-found]
import workflows as W  # type: ignore[import-not-found]


class QualityModeAndPolicyTests(unittest.TestCase):
    def test_default_quality_is_4k_auto(self):
        cfg = P.validate_generation({"engine": "ltx", "prompt": "A doctor walking"}, [])
        self.assertEqual(cfg["upscale"], "4k_auto")

    def test_all_quality_modes_accepted(self):
        for q in ("720p", "1080p", "4k_auto", "4k_native", "4k", "none"):
            cfg = P.validate_generation({"engine": "ltx", "prompt": "test", "upscale": q}, [])
            self.assertEqual(cfg["upscale"], q)

    def test_target_dimensions_preserve_aspect_ratio(self):
        self.assertEqual(UP.target_dimensions_for_quality("4k_auto", "16:9"), (3840, 2160))
        self.assertEqual(UP.target_dimensions_for_quality("4k_auto", "9:16"), (2160, 3840))
        self.assertEqual(UP.target_dimensions_for_quality("1080p", "16:9"), (1920, 1080))
        self.assertEqual(UP.target_dimensions_for_quality("1080p", "9:16"), (1080, 1920))
        self.assertEqual(UP.target_dimensions_for_quality("720p", "16:9"), (1280, 720))
        self.assertEqual(UP.target_dimensions_for_quality("4k_auto", "1:1"), (2160, 2160))

    def test_h3_workflows_include_memory_optimization(self):
        wf1, _ = W.build_h3("test", seconds=5.0, preset="master", aspect="16:9", seed=42)
        self.assertIn("mem_opt", wf1)
        self.assertEqual(wf1["mem_opt"]["class_type"], "H3MemoryOptimization")

        wf2, _ = W.build_h3_ref("test", seconds=5.0, preset="master", aspect="16:9", seed=42, ref_images=["a.png"])
        self.assertIn("mem_opt", wf2)
        self.assertEqual(wf2["mem_opt"]["class_type"], "H3MemoryOptimization")

        wf3, _ = W.build_h3_charswap("test", seconds=5.0, preset="v15_master", aspect="16:9", seed=42, ref_images=["a.png"])
        self.assertIn("mem_opt", wf3)
        self.assertEqual(wf3["mem_opt"]["class_type"], "H3MemoryOptimization")

    def test_telemetry_includes_gpu_and_ram_gb(self):
        tel = HW.telemetry()
        self.assertIn("gpu", tel)
        self.assertIn("mem_free_pct", tel)
        self.assertIn("ram_used_gb", tel)
        self.assertEqual(tel["ram_total_gb"], 64.0)

    def test_failure_cause_analysis_and_recovery_flags(self):
        d1 = UP.analyze_failure_cause("RuntimeError: MPS backend out of memory", stage="4k_upscale")
        self.assertEqual(d1["category"], "mps_memory_pressure")
        self.assertTrue(d1["recoverable_without_regen"])

        d2 = UP.analyze_failure_cause("Cannot connect to host 127.0.0.1:8188", stage="rendering")
        self.assertEqual(d2["category"], "comfy_daemon_connection")
        self.assertTrue(d2["recoverable_without_regen"])


class MetalAIUpscalerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_end_to_end_4k_ai_upscale_pipeline_and_verification(self):
        with tempfile.TemporaryDirectory(prefix="ovs_4k_test_") as tmp:
            tmp_dir = Path(tmp)
            src_clip = tmp_dir / "src_720p.mp4"
            out_4k = tmp_dir / "out_4k.mp4"

            # Create 1-second 24fps 1280x720 test video with 48kHz stereo audio
            cmd = [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=24:duration=1.0",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                str(src_clip),
            ]
            subprocess.run(cmd, check=True)

            job = {
                "id": "test4k01",
                "upscale": "4k_auto",
                "aspect": "16:9",
                "log": [],
                "settings": {"delivery_upscale": "4k_auto", "upscaler_model": "clear_reality_x4"},
            }

            final_path = await UP.run_ai_upscale_pipeline(src_clip, out_4k, job)
            self.assertTrue(final_path.is_file())
            self.assertIn("quality_report", job)
            q = job["quality_report"]
            self.assertTrue(q["verified"])
            self.assertEqual(q["width"], 3840)
            self.assertEqual(q["height"], 2160)
            self.assertEqual(q["fps"], 24.0)
            self.assertTrue(q["has_audio"])
            self.assertTrue(q["audio_sync_ok"])


if __name__ == "__main__":
    unittest.main()
