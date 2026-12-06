"""Integration and HTTP tests for OpenJutsu Studio inside Oryvia Video Studio."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import openjutsu as OJ  # type: ignore[import-not-found]
import server as S  # type: ignore[import-not-found]


class OpenJutsuValidationAndHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved_jobs, self.saved_queue = S.JOBS, S.QUEUE
        S.JOBS, S.QUEUE = {}, asyncio.Queue()
        self.persist = patch.object(S, "persist_jobs")
        self.persist.start()
        app = S.make_app()
        # Prevent background worker from auto-running queued test jobs during HTTP queue tests
        app.on_startup.clear()
        app.on_shutdown.clear()
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.persist.stop()
        S.JOBS, S.QUEUE = self.saved_jobs, self.saved_queue

    async def test_openjutsu_catalog_endpoint(self):
        res = await self.client.get("/api/openjutsu/catalog")
        self.assertEqual(res.status, 200)
        data = await res.json()
        self.assertEqual(len(data["modes"]), 7)
        self.assertGreaterEqual(len(data["light_looks"]), 9)

    async def test_openjutsu_job_queueing_all_modes(self):
        with tempfile.TemporaryDirectory(prefix="oj_http_test_") as tmp:
            tmp_dir = Path(tmp)
            vid = tmp_dir / "test.mp4"
            ref = tmp_dir / "ref.png"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=1", "-pix_fmt", "yuv420p", str(vid)],
                check=True,
            )
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=256x256:d=0.1", "-frames:v", "1", str(ref)],
                check=True,
            )

            for mode in OJ.OPENJUTSU_MODES:
                fd = aiohttp.FormData()
                fd.add_field("oj_mode", mode)
                fd.add_field("upscale", "4k_auto")
                fd.add_field("target_video", vid.read_bytes(), filename="test.mp4", content_type="video/mp4")
                fd.add_field("reference_image", ref.read_bytes(), filename="ref.png", content_type="image/png")
                res = await self.client.post("/api/openjutsu/run", data=fd)
                self.assertEqual(res.status, 200, f"Failed for mode {mode}: {await res.text()}")
                job = await res.json()
                self.assertEqual(job["type"], "openjutsu")
                self.assertEqual(job["oj_mode"], mode)
                self.assertEqual(job["upscale"], "4k_auto")


if __name__ == "__main__":
    unittest.main()
