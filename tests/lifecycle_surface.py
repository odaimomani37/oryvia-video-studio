#!/usr/bin/env python3
"""Exercise real submit -> backend restart/adoption -> targeted cancel.
Only touches the test job created here; NEVER restarts ComfyUI or globally interrupts.
"""
import asyncio
import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path
import aiohttp
ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:8890'
COMFY='http://127.0.0.1:8188'
RECEIPT=ROOT/'evidence/lifecycle-surface.json'
r={'status':'starting','at':time.time(),'events':[]}
def save():RECEIPT.write_text(json.dumps(r,ensure_ascii=False,indent=2))
def get(base,path):
    with urllib.request.urlopen(base+path,timeout=10) as f:return json.load(f)
def event(name,data):
    r['events'].append({'name':name,'at':time.time(),'data':data});save()
async def main():
    assert not get(BASE,'/api/jobs')['current'],'App is active, refusing lifecycle test'
    q=get(COMFY,'/queue');assert not q['queue_running'] and not q['queue_pending'],'ComfyUI active'
    async with aiohttp.ClientSession() as session:
        fd=aiohttp.FormData()
        for k,v in {'engine':'ltx','preset':'draft','seconds':'3','aspect':'16:9','seed':'73047','upscale':'none','enhance':'0',
                    'prompt':'A red ceramic mug on a wooden table beside a window. Thin steam rises continuously. Soft daylight from camera left, static camera, quiet room ambience.'}.items():fd.add_field(k,v)
        fd.add_field('unused',b'',filename='empty.png')
        async with session.post(BASE+'/api/generate',data=fd) as response:
            payload=await response.json();assert response.status==200,payload
        job=payload['jobs'][0];jid=job['id'];r['job_id']=jid;save()
        end=time.monotonic()+120
        while time.monotonic()<end:
            job=get(BASE,'/api/jobs/'+jid)
            if job.get('prompt_id'):break
            assert job['status'] in ('queued','running'),job
            await asyncio.sleep(1)
        else:raise RuntimeError('No prompt id before bounded deadline')
        pid=job['prompt_id'];r['prompt_id']=pid
        event('submitted',{'job':jid,'prompt_id':pid})
        # Restart only our own lightweight backend, not the inference server.
        pids=subprocess.check_output(['/usr/sbin/lsof','-t','-iTCP:8890','-sTCP:LISTEN'],text=True).split()
        assert len(pids)==1,pids
        backend_pid=int(pids[0])
        command=subprocess.check_output(['/bin/ps','-p',str(backend_pid),'-o','command='],text=True)
        assert 'oryvia-video-studio/backend/server.py' in command,command
        os.kill(backend_pid,signal.SIGTERM)
        await asyncio.sleep(3)
        disk=json.loads((Path.home()/'Library/Application Support/OryviaVideoStudio/jobs.json').read_text())
        own=next(j for j in disk if j['id']==jid)
        assert own['status']=='running',own
        assert own['prompt_id']==pid,own
        event('restart_preserved_job_on_disk',{'status':own['status'],'prompt_id':own['prompt_id']})
        subprocess.run(['osascript','-e','tell application "Oryvia Video Studio" to quit'],check=True)
        subprocess.run(['open','-a','/Applications/Oryvia Video Studio.app'],check=True)
        end=time.monotonic()+40
        while time.monotonic()<end:
            try:
                job=get(BASE,'/api/jobs/'+jid)
            except OSError:
                await asyncio.sleep(1);continue
            if get(BASE,'/api/jobs')['current']==jid:break
            await asyncio.sleep(1)
        else:raise RuntimeError('App failed to adopt existing render')
        assert job['prompt_id']==pid,job
        event('adopted_same_prompt_id',{'prompt_id':job['prompt_id'],'phase':job['phase']})
        async with session.post(BASE+'/api/jobs/'+jid+'/cancel') as response:
            data=await response.json();assert response.status==200,data
        event('targeted_cancel_requested',{'status':data['status']})
        end=time.monotonic()+90
        while time.monotonic()<end:
            job=get(BASE,'/api/jobs/'+jid)
            if job['status']=='cancelled':break
            await asyncio.sleep(2)
        else:raise RuntimeError('Cancel did not reach terminal state')
        q=get(COMFY,'/queue')
        assert not any(item[1]==pid for item in q['queue_running']+q['queue_pending']),q
        event('cancel_confirmed',{'status':job['status'],'own_prompt_in_queue':False})
        # Prove the worker survived the recovered cancellation using a second preflight job.
        fd=aiohttp.FormData()
        for k,v in {'engine':'ltx','preset':'draft','seconds':'3','aspect':'16:9','enhance':'0','prompt':'Worker liveness test: one ceramic mug on a table.'}.items():fd.add_field(k,v)
        fd.add_field('unused',b'',filename='empty.png')
        async with session.post(BASE+'/api/generate',data=fd) as response:payload=await response.json()
        jid2=payload['jobs'][0]['id'];r['second_job_id']=jid2;save()
        end=time.monotonic()+20
        while time.monotonic()<end:
            job2=get(BASE,'/api/jobs/'+jid2)
            if job2['status']=='running':break
            await asyncio.sleep(.2)
        else:raise RuntimeError('Queue worker dead after recovered cancellation')
        async with session.post(BASE+'/api/jobs/'+jid2+'/cancel') as response:data=await response.json()
        end=time.monotonic()+90
        while time.monotonic()<end:
            job2=get(BASE,'/api/jobs/'+jid2)
            if job2['status']=='cancelled':break
            await asyncio.sleep(1)
        else:raise RuntimeError('Second cancel failed')
        event('worker_survived_recovery_cancel',{'second_job':jid2,'status':job2['status']})
    r['status']='passed';r['finished']=time.time();save();print(json.dumps(r,indent=2),flush=True)
try:asyncio.run(main())
except Exception as exc:
    r['status']='error';r['error']=str(exc);save();raise
