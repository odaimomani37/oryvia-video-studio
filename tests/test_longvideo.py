"""Tests for the Long-Video Multi-Scene Pipeline, Storyboard Planning, and FFmpeg Assembly."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import storyboard as SB
import longvideo as LV


class StoryboardTests(unittest.TestCase):
    def test_plan_scene_durations_sums_to_exact_total(self):
        test_cases = [5.0, 10.0, 30.0, 60.0, 300.0, 900.0, 1800.0, 15.0, 33.5, 47.0]
        for total in test_cases:
            with self.subTest(total=total):
                scenes = SB.plan_scene_durations(total, default_clip=5.0)
                self.assertAlmostEqual(sum(scenes), total, places=2)
                # Ensure no scene is degenerate (< 2.5s) unless total itself is smaller
                if total >= 5.0:
                    for d in scenes:
                        self.assertGreaterEqual(d, 2.5)

    def test_storyboard_30_minutes_planning(self):
        total = 1800.0  # 30 minutes
        scenes = SB.plan_scene_durations(total, default_clip=5.0)
        self.assertEqual(len(scenes), 360)
        self.assertEqual(sum(scenes), 1800.0)

    def test_deterministic_storyboard_structure(self):
        prompt = "A cinematic drone shot flies across an alpine valley at dawn. Gentle fog rolls over the evergreen pine trees."
        sb = SB.generate_deterministic_storyboard(prompt, total_seconds=30.0, default_clip=5.0)
        self.assertEqual(len(sb), 6)
        self.assertEqual(sb[0]["scene"], 1)
        self.assertIn("Scene 1", sb[0]["prompt"])
        self.assertIn("Continuing seamlessly", sb[1]["prompt"])
        self.assertEqual(sum(s["duration"] for s in sb), 30.0)


class FFmpegAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ovs_test_longvid_"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def create_synthetic_clip(self, filename: str, duration: float = 2.0, color: str = "blue") -> Path:
        """Create a valid synthetic video with audio using FFmpeg test filters."""
        clip_path = self.tmp / filename
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s=640x360:r=24:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-movflags", "+faststart", str(clip_path)
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, f"Synthetic clip creation failed: {r.stderr}")
        self.assertTrue(clip_path.exists())
        return clip_path

    def test_extract_last_frame(self):
        clip = self.create_synthetic_clip("clip1.mp4", duration=2.0, color="red")
        png_out = self.tmp / "last_frame.png"
        res = LV.extract_last_frame(clip, png_out)
        self.assertTrue(res.exists())
        self.assertGreater(res.stat().st_size, 500)

    def test_normalize_and_assemble_multi_scenes(self):
        # Create 3 synthetic 2.0s segments
        clip1 = self.create_synthetic_clip("clip1.mp4", duration=2.0, color="red")
        clip2 = self.create_synthetic_clip("clip2.mp4", duration=2.0, color="green")
        clip3 = self.create_synthetic_clip("clip3.mp4", duration=2.0, color="blue")

        norm1 = LV.normalize_scene_clip(clip1, self.tmp / "norm1.mp4", target_duration=2.0, fps=24)
        norm2 = LV.normalize_scene_clip(clip2, self.tmp / "norm2.mp4", target_duration=2.0, fps=24)
        norm3 = LV.normalize_scene_clip(clip3, self.tmp / "norm3.mp4", target_duration=2.0, fps=24)

        # Assemble into single final video (cut)
        final_mp4 = self.tmp / "assembled.mp4"
        assembled = LV.assemble_scenes(
            [norm1, norm2, norm3],
            final_mp4,
            target_duration=6.0,
            fps=24,
            transition="cut",
            delivery_upscale="none",
            aspect="16:9"
        )

        self.assertTrue(assembled.exists())
        probe = LV.ffprobe(assembled)
        v_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
        a_stream = next(s for s in probe["streams"] if s["codec_type"] == "audio")
        self.assertIsNotNone(v_stream)
        self.assertIsNotNone(a_stream)

        dur = float(probe["format"]["duration"])
        self.assertAlmostEqual(dur, 6.0, delta=0.1)

        # Integrity decode test
        decoded = subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(assembled), "-f", "null", "-"],
            capture_output=True, text=True
        )
        self.assertEqual(decoded.returncode, 0, f"Decode verification failed: {decoded.stderr}")


if __name__ == "__main__":
    unittest.main()
