"""Tests for the Character Swap & Face Swap subsystem in Oryvia Video Studio."""
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server as S
import policy as P
import characterswap as CS


class CharacterSwapPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ovs_test_cswap_policy_"))
        self.ref_img = self.tmp / "ref.png"
        Image.new("RGB", (256, 256), color=(200, 150, 100)).save(self.ref_img)
        self.tgt_vid = self.tmp / "target.mp4"
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=1.0",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
            "-c:v", "libx264", "-c:a", "aac", str(self.tgt_vid)
        ]
        subprocess.run(cmd, check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_valid_character_swap_validation(self):
        fields = {
            "model": "coreml_neural",
            "quality": "max",
            "face_selector": "large-small",
            "swap_strength": "0.95",
            "expression_factor": "90",
            "use_occlusion": "1",
            "upscale": "1080p",
        }
        files = {
            "reference_image": str(self.ref_img),
            "target_video": str(self.tgt_vid),
        }
        cfg = P.validate_character_swap(fields, files, S.SETTINGS)
        self.assertEqual(cfg["type"], "character_swap")
        self.assertEqual(cfg["model"], "coreml_neural")
        self.assertEqual(cfg["swap_strength"], 0.95)
        self.assertEqual(cfg["expression_factor"], 90)
        self.assertEqual(cfg["upscale"], "1080p")

    def test_h3_charswap_lora_models_accepted(self):
        for model in ("h3_v15", "h3_v1"):
            fields = {"model": model, "quality": "high"}
            files = {"reference_image": str(self.ref_img), "target_video": str(self.tgt_vid)}
            cfg = P.validate_character_swap(fields, files, S.SETTINGS)
            self.assertEqual(cfg["model"], model)

    def test_missing_inputs_rejected(self):
        with self.assertRaisesRegex(ValueError, "Referenzfoto"):
            P.validate_character_swap({}, {"target_video": str(self.tgt_vid)})
        with self.assertRaisesRegex(ValueError, "Zielvideo"):
            P.validate_character_swap({}, {"reference_image": str(self.ref_img)})

    def test_invalid_parameters_rejected(self):
        files = {"reference_image": str(self.ref_img), "target_video": str(self.tgt_vid)}
        with self.assertRaisesRegex(ValueError, "Modell"):
            P.validate_character_swap({"model": "invalid_model"}, files)
        with self.assertRaisesRegex(ValueError, "Stärke"):
            P.validate_character_swap({"swap_strength": "2.5"}, files)
        with self.assertRaisesRegex(ValueError, "Gesichtsauswahl"):
            P.validate_character_swap({"face_selector": "unknown_selector"}, files)


class CharacterSwapHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ovs_test_cswap_http_"))
        self.ref_img = self.tmp / "ref.png"
        Image.new("RGB", (256, 256), color=(200, 150, 100)).save(self.ref_img)
        self.tgt_vid = self.tmp / "target.mp4"
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=1.0",
            "-c:v", "libx264", str(self.tgt_vid)
        ]
        subprocess.run(cmd, check=True)

        self.saved_jobs, self.saved_queue = S.JOBS, S.QUEUE
        S.JOBS, S.QUEUE = {}, asyncio.Queue()
        self.persist = patch.object(S, "persist_jobs")
        self.persist.start()

        app = web.Application(middlewares=[S.local_only])
        app.router.add_post("/api/character-swap", S.api_character_swap)
        app.router.add_get("/api/character-swap/source-videos", S.api_source_videos)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.persist.stop()
        S.JOBS, S.QUEUE = self.saved_jobs, self.saved_queue
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_character_swap_api_queueing(self):
        f = aiohttp.FormData()
        f.add_field("reference_image", self.ref_img.read_bytes(), filename="ref.png", content_type="image/png")
        f.add_field("target_video", self.tgt_vid.read_bytes(), filename="target.mp4", content_type="video/mp4")
        f.add_field("model", "coreml_neural")
        f.add_field("quality", "max")

        res = await self.client.post("/api/character-swap", data=f)
        self.assertEqual(res.status, 200)
        data = await res.json()
        self.assertEqual(data["type"], "character_swap")
        self.assertEqual(data["model"], "coreml_neural")
        self.assertEqual(S.QUEUE.qsize(), 1)

    async def test_source_videos_listing(self):
        S.JOBS["v1"] = {
            "id": "v1", "status": "done", "created": time.time(), "duration_s": 5,
            "prompt": "Test video 1", "output": str(self.tgt_vid), "native": str(self.tgt_vid)
        }
        res = await self.client.get("/api/character-swap/source-videos")
        self.assertEqual(res.status, 200)
        data = await res.json()
        self.assertEqual(len(data["videos"]), 1)
        self.assertEqual(data["videos"][0]["id"], "v1")


if __name__ == "__main__":
    unittest.main()
