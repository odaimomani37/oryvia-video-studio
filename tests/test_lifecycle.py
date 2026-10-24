"""Regression tests from independent review; all model/network side effects mocked."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from aiohttp.test_utils import make_mocked_request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import server as S


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.saved = S.JOBS, S.QUEUE, dict(S.CURRENT)
        S.JOBS, S.QUEUE = {}, asyncio.Queue()
        self.persist = patch.object(S, 'persist_jobs')
        self.persist.start()

    async def asyncTearDown(self):
        S.JOBS, S.QUEUE, current = self.saved
        S.CURRENT.update(current)
        self.persist.stop()

    async def test_preflight_cancel_response_is_not_running(self):
        S.JOBS['a'] = {'id': 'a', 'status': 'running', 'created': 0, 'phase': 'waiting'}
        req = make_mocked_request('POST', '/api/jobs/a/cancel', match_info={'id':'a'})
        response = await S.api_cancel(req)
        self.assertIn(json.loads(response.body)['status'], ('cancelling','cancelled'))

    async def test_recovered_cancel_does_not_kill_recovery_or_next_job(self):
        S.JOBS.update({
            'a': {'id':'a','created':0,'_resume':True,'status':'cancelling','prompt_id':'p','cancel_requested':True},
            'b': {'id':'b','created':1,'_resume':True,'status':'queued'},
        })
        async def req(*args, **kw):
            url=args[2]
            if '/history/' in url:
                return 200, {'p':{'status':{'completed':False}}}
            return 200, {'queue_running':[[0,'p']], 'queue_pending':[]}
        with patch.object(S, 'comfy_alive', AsyncMock(return_value=True)), patch.object(S, 'http_json', req), patch.object(S, 'track', AsyncMock(side_effect=asyncio.CancelledError)):
            await S.recover_jobs()
        self.assertEqual(S.JOBS['a']['status'],'cancelled')
        self.assertEqual(await S.QUEUE.get(),'b')
        self.assertIsNone(S.CURRENT['job'])

    async def test_cancelled_preflight_is_not_requeued_after_restart(self):
        S.JOBS['a']={'id':'a','created':0,'_resume':True,'status':'cancelling','cancel_requested':True}
        await S.recover_jobs()
        self.assertEqual(S.JOBS['a']['status'],'cancelled')
        self.assertTrue(S.QUEUE.empty())

    async def test_shutdown_preserves_submitted_job_for_recovery(self):
        job={'id':'a','created':0,'started':0,'status':'running','prompt_id':'p','log':[],
             'engine':'ltx','prompt':'test','seconds':3,'seed':1,'preset':'max','aspect':'16:9',
             'settings':{**S.SETTINGS,'keep_awake':False,'free_memory_before_render':False},
             'images':[],'enhance':False}
        S.JOBS['a']=job
        with patch.object(S,'SHUTTING_DOWN',True), patch.object(S.HW,'ensure_comfy',AsyncMock(side_effect=asyncio.CancelledError)):
            await S.run_job(job)
        self.assertEqual(job['status'],'running')
        self.assertNotIn('finished',job)

    async def test_missing_history_and_queue_terminates_tracking(self):
        session=Mock()
        session.ws_connect.side_effect=OSError('disconnected')
        calls = 0
        async def req(*args,**kw):
            nonlocal calls
            calls += 1
            if calls > 6:
                raise RuntimeError('test sentinel: tracking did not stop')
            return (200, {}) if '/history/' in args[2] else (200, {'queue_running':[], 'queue_pending':[]})
        with patch.object(S, 'http_json', req), patch.object(S.asyncio, 'sleep', AsyncMock()):
            with self.assertRaisesRegex(RuntimeError, 'nicht mehr'):
                await asyncio.wait_for(S.track(session,'p','c',{'log':[]}),timeout=1)

    async def test_external_interruption_is_cancelled_not_generic_error(self):
        session=Mock()
        session.ws_connect.side_effect=OSError('disconnected')
        history={'p':{'status':{'status_str':'error','messages':[['execution_interrupted',{}]]}}}
        with patch.object(S,'http_json',AsyncMock(return_value=(200,history))), patch.object(S.asyncio,'sleep',AsyncMock()):
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(S.track(session,'p','c',{'log':[]}),timeout=1)


class ProbeTests(unittest.TestCase):
    def test_unknown_frame_count_can_be_validated(self):
        probe={'streams':[{'codec_type':'video','width':640,'height':480,'nb_frames':'N/A'}], 'format':{'duration':'3'}}
        with patch.object(S,'ffprobe', return_value={'streams':[{'codec_type':'video','width':640,'height':480,'nb_read_frames':'73'}]}):
            self.assertTrue(S.has_video_frames(Path('test.mp4'),probe))


if __name__=='__main__':
    unittest.main()
