"""HTTP tests use the real handlers on an ephemeral local port; no generation worker."""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server as S


class HTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved_jobs, self.saved_queue = S.JOBS, S.QUEUE
        S.JOBS, S.QUEUE = {}, asyncio.Queue()
        self.persist = patch.object(S, "persist_jobs")
        self.persist.start()
        app = web.Application(middlewares=[S.local_only])
        app.router.add_get("/api/config", S.api_config)
        app.router.add_post("/api/generate", S.api_generate)
        app.router.add_post("/api/settings", S.api_settings)
        app.router.add_post("/api/jobs/{id}/pause", S.api_pause)
        app.router.add_post("/api/jobs/{id}/resume", S.api_resume)
        app.router.add_post("/api/jobs/{id}/cancel", S.api_cancel)
        app.router.add_delete("/api/jobs/{id}", S.api_delete)
        app.router.add_get("/api/prompt/templates", S.api_prompt_templates)
        app.router.add_post("/api/prompt/enhance", S.api_prompt_enhance)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.persist.stop()
        S.JOBS, S.QUEUE = self.saved_jobs, self.saved_queue

    def form(self, **fields):
        f = aiohttp.FormData()
        # file-like part forces actual multipart; there is no generation worker here.
        f.add_field("unused", b"", filename="empty.png")
        for k, v in {"prompt": "A wave moves toward shore", "engine": "ltx", **fields}.items():
            f.add_field(k, str(v))
        return f

    async def test_generation_is_queued_then_targeted_cancelled(self):
        response = await self.client.post("/api/generate", data=self.form())
        self.assertEqual(response.status, 200)
        data = await response.json()
        jid = data["jobs"][0]["id"]
        self.assertEqual(S.QUEUE.qsize(), 1)
        self.assertFalse(data["jobs"][0]["enhance"])
        denied = await self.client.delete(f"/api/jobs/{jid}")
        self.assertEqual(denied.status, 409)
        cancelled = await self.client.post(f"/api/jobs/{jid}/cancel")
        self.assertEqual((await cancelled.json())["status"], "cancelled")
        deleted = await self.client.delete(f"/api/jobs/{jid}")
        self.assertTrue((await deleted.json())["files_preserved"])

    async def test_unknown_engine_and_nan_never_reach_queue(self):
        for fields in ({"engine": "wrong"}, {"seconds": "nan"}, {"preset": "nonsense"}):
            response = await self.client.post("/api/generate", data=self.form(**fields))
            self.assertEqual(response.status, 400)
        self.assertEqual(S.QUEUE.qsize(), 0)

    async def test_cross_origin_cannot_start_generation(self):
        response = await self.client.post("/api/generate", data=self.form(), headers={"Origin": "https://example.com"})
        self.assertEqual(response.status, 403)
        self.assertEqual(S.QUEUE.qsize(), 0)

    async def test_host_rebinding_is_rejected(self):
        response = await self.client.get("/api/config", headers={"Host": "attacker.example"})
        self.assertEqual(response.status, 403)

    async def test_illegal_settings_do_not_mutate_state(self):
        before = dict(S.SETTINGS)
        response = await self.client.post("/api/settings", json={"ltx_image_strength": 6})
        self.assertEqual(response.status, 400)
        self.assertEqual(before, S.SETTINGS)

    async def test_h3_is_available_and_can_queue(self):
        response = await self.client.post("/api/generate", data=self.form(engine="h3"))
        self.assertEqual(response.status, 200)
        self.assertEqual(S.QUEUE.qsize(), 1)

    async def test_long_video_queuing_and_pause_resume(self):
        # Test 30-minute (1800s) job queuing
        response = await self.client.post("/api/generate", data=self.form(seconds=1800, fps=24, transition="cut"))
        self.assertEqual(response.status, 200)
        data = await response.json()
        jid = data["jobs"][0]["id"]
        self.assertEqual(data["jobs"][0]["seconds"], 1800.0)
        self.assertEqual(data["jobs"][0]["fps"], 24)
        self.assertEqual(data["jobs"][0]["transition"], "cut")

        # Test pause on queued job
        p_res = await self.client.post(f"/api/jobs/{jid}/pause")
        self.assertEqual(p_res.status, 200)
        self.assertEqual((await p_res.json())["status"], "paused")

        # Test resume on paused job
        r_res = await self.client.post(f"/api/jobs/{jid}/resume")
        self.assertEqual(r_res.status, 200)
        self.assertEqual((await r_res.json())["status"], "queued")

    async def test_prompt_templates_and_enhance_endpoint(self):
        # 1. Test templates list
        res = await self.client.get("/api/prompt/templates")
        self.assertEqual(res.status, 200)
        data = await res.json()
        self.assertIn("templates", data)
        self.assertGreaterEqual(len(data["templates"]), 4)

        # 2. Test prompt enhance validation
        empty_res = await self.client.post("/api/prompt/enhance", json={"prompt": ""})
        self.assertEqual(empty_res.status, 400)

        with patch.object(S, "enhance", return_value="Enhanced prompt output"):
            ok_res = await self.client.post("/api/prompt/enhance", json={"prompt": "A girl walks in park", "engine": "ltx"})
            self.assertEqual(ok_res.status, 200)
            ok_data = await ok_res.json()
            self.assertTrue(ok_data["ok"])
            self.assertEqual(ok_data["enhanced_prompt"], "Enhanced prompt output")


if __name__ == "__main__":
    unittest.main()
