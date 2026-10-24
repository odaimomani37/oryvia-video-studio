"""Regression tests for API boundaries, native frame grids and job persistence."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import workflows as W
import policy as P


class PolicyTests(unittest.TestCase):
    def test_unknown_engine_is_rejected(self):
        with self.assertRaises(ValueError):
            P.validate_generation({"engine": "anything", "prompt": "test"}, [])

    def test_invalid_duration_is_rejected(self):
        for value in ("NaN", "-8", "0", "2", "1801", "5000", "abc"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                P.validate_generation({"engine": "ltx", "prompt": "test", "seconds": value}, [])

    def test_valid_long_video_durations_accepted(self):
        for seconds in (5, 10, 30, 60, 300, 600, 900, 1200, 1800, 45.5):
            cfg = P.validate_generation({"engine": "ltx", "prompt": "test", "seconds": seconds}, [])
            self.assertEqual(cfg["seconds"], float(seconds))

    def test_fps_and_transition_validation(self):
        for fps in (24, 30, 60):
            cfg = P.validate_generation({"engine": "ltx", "prompt": "test", "fps": fps}, [])
            self.assertEqual(cfg["fps"], fps)
        for transition in ("cut", "crossfade"):
            cfg = P.validate_generation({"engine": "ltx", "prompt": "test", "transition": transition}, [])
            self.assertEqual(cfg["transition"], transition)
        with self.assertRaises(ValueError):
            P.validate_generation({"engine": "ltx", "prompt": "test", "fps": 120}, [])
        with self.assertRaises(ValueError):
            P.validate_generation({"engine": "ltx", "prompt": "test", "transition": "wipe"}, [])

    def test_image_aspect_needs_image(self):
        with self.assertRaises(ValueError):
            P.validate_generation({"engine": "ltx", "prompt": "test", "aspect": "image"}, [])

    def test_no_silent_dropping_of_extra_images(self):
        with self.assertRaises(ValueError):
            P.validate_generation({"engine": "ltx", "prompt": "test"}, ["a", "b"])

    def test_offline_is_default(self):
        cfg = P.validate_generation({"engine": "ltx", "prompt": "test"}, [])
        self.assertFalse(cfg["enhance"])
        self.assertEqual(cfg["preset"], "max")

    def test_h3_is_unlocked_and_available(self):
        self.assertTrue(P.h3_authorized())
        self.assertTrue(P.engines()["h3"]["available"])
        self.assertTrue(P.engines()["h3ref"]["available"])
        cfg = P.validate_generation({"engine": "h3", "prompt": "test"}, [])
        self.assertEqual(cfg["engine"], "h3")

    def test_h3_charswap_is_installed_and_available(self):
        self.assertTrue(W.h3_charswap_installed())
        self.assertTrue(P.engines()["h3charswap"]["available"])
        cfg = P.validate_generation({"engine": "h3charswap", "prompt": "swap character", "preset": "v15_master"}, ["a.png"])
        self.assertEqual(cfg["engine"], "h3charswap")
        self.assertEqual(cfg["preset"], "v15_master")

    def test_h3_charswap_graph_construction(self):
        wf, meta = W.build_h3_charswap("swap character", seconds=5.0, preset="v15_master", aspect="16:9", seed=42, ref_images=["ref1.png", "ref2.png"])
        self.assertEqual(meta["engine"], "h3charswap")
        self.assertEqual(meta["lora"], "h3_character_swap_v1.5.safetensors")
        self.assertIn("lora_swap", wf)
        self.assertEqual(wf["lora_swap"]["inputs"]["lora_name"], "h3_character_swap_v1.5.safetensors")
        self.assertEqual(wf["lora_swap"]["inputs"]["strength_model"], 1.0)

    def test_wan5_is_available_with_notice(self):
        self.assertTrue(P.engines()["wan5"]["available"])
        self.assertIn("MPS-Tests", P.engines()["wan5"]["quality_notice"])
        cfg = P.validate_generation({"engine": "wan5", "prompt": "test"}, [])
        self.assertEqual(cfg["engine"], "wan5")

    def test_escaping_all_html_attribute_chars(self):
        html = (Path(__file__).resolve().parents[1] / "web/app.js").read_text()
        self.assertIn("function esc(", html)
        self.assertNotIn("j.prompt.replace(/</g", html)

    def test_active_jobs_cannot_be_deleted(self):
        for status in ("queued", "running", "cancelling"):
            self.assertFalse(P.can_delete({"status": status}))
        self.assertTrue(P.can_delete({"status": "done"}))

    def test_internal_tasks_not_serialized(self):
        payload = P.serializable_jobs([{"id": "a", "created": 0, "_task": object(), "_wf": object()}])
        self.assertEqual(json.loads(json.dumps(payload)), [{"id": "a", "created": 0}])


class WorkflowTests(unittest.TestCase):
    def test_ltx_native_grid_and_deterministic_seeds(self):
        for seconds in (3, 4, 5, 6, 8, 10):
            self.assertEqual(W.ltx_frames(seconds) % 8, 1)
        for aspect in ("16:9", "9:16", "1:1", "21:9"):
            graph, meta = W.build_ltx("A wave", seconds=5, preset="max", aspect=aspect, seed=42)
            self.assertEqual(meta["width"] % 64, 0)
            self.assertEqual(meta["height"] % 64, 0)
            self.assertEqual(graph["405:339"]["inputs"]["noise_seed"], 42)
            self.assertNotIn("409", graph)

    def test_ltx_real_i2v_conditions_both_passes(self):
        graph, _ = W.build_ltx("A wave", seconds=3, preset="high", aspect="image", seed=2,
                               image_name="test.png", image_size=(1200, 800))
        self.assertEqual(graph["405:377"]["inputs"]["video_latent"], ["ovs_i2v_base", 0])
        self.assertEqual(graph["405:340"]["inputs"]["video_latent"], ["ovs_i2v_up", 0])
        self.assertEqual(graph["ovs_i2v_up"]["inputs"]["strength"], 1)

    def test_h3_master_has_no_turbo_and_preserves_defaults(self):
        graph, meta = W.build_h3_ref("test", seconds=8, preset="master", aspect="9:16", seed=1, ref_images=["a.png"])
        self.assertEqual(meta["frames"], 192)
        self.assertEqual(graph["sched"]["inputs"]["steps"], 25)
        self.assertEqual(graph["sched"]["inputs"]["scheduler"], "beta")
        self.assertEqual(graph["cond"]["inputs"]["ref_image_size"], "max")
        self.assertNotIn("lora", graph)

    def test_wan_official_noise_boundary_and_guidance(self):
        for image in (None, "a.png"):
            graph, meta = W.build_wan14("test",seconds=3,preset="max",aspect="16:9",seed=7,image_name=image)
            shift=5.0 if image else 12.0
            boundary=0.9 if image else 0.875
            self.assertEqual(graph["shift_high"]["inputs"]["shift"],shift)
            switch=graph["sample_high"]["inputs"]["end_at_step"]
            def sigma(index):
                t=1-(int(index*1000/40)/1000)
                return shift*t/(1+(shift-1)*t)
            self.assertGreaterEqual(sigma(switch-1),boundary)
            self.assertLess(sigma(switch),boundary)
            self.assertEqual(graph["sample_low"]["inputs"]["start_at_step"],switch)
            self.assertEqual(graph["sample_high"]["inputs"]["cfg"],3.5 if image else 4.0)
            self.assertEqual(graph["sample_low"]["inputs"]["cfg"],3.5 if image else 3.0)

    def test_wan_high_and_low_experts_are_chained(self):
        graph, meta = W.build_wan14("test", seconds=3, preset="high", aspect="16:9", seed=7)
        self.assertEqual(graph["sample_low"]["inputs"]["add_noise"], "disable")
        self.assertEqual(graph["sample_low"]["inputs"]["latent_image"], ["sample_high", 0])
        self.assertEqual(meta["frames"] % 4, 1)
        self.assertIn("T2V", graph["unet_high"]["inputs"]["unet_name"])
        graph2, _ = W.build_wan14("test", seconds=3, preset="high", aspect="16:9", seed=7, image_name="a.png")
        self.assertIn("I2V", graph2["unet_high"]["inputs"]["unet_name"])


if __name__ == "__main__":
    unittest.main()
