#!/usr/bin/env python3
"""Wait for Wan weights + idle app, then real T2V/I2V A14B acceptance renders.
No restart/cancel/substitution; receipts and timeouts remain explicit.
"""
import asyncio
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
import aiohttp

ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:8890'
RECEIPT=ROOT/'evidence/wan14-acceptance.json'
sys.path.insert(0,str(ROOT/'backend'))
import workflows as W
import hardware as HW

receipt={'status':'waiting_for_weights','started':time.time(),'jobs':[],'telemetry':[]}
def save():
    tmp=RECEIPT.with_suffix('.tmp')
    tmp.write_text(json.dumps(receipt,indent=2,ensure_ascii=False))
    tmp.replace(RECEIPT)

def get(path):
    with urllib.request.urlopen(BASE+path,timeout=15) as r:return json.load(r)

async def main():
    save()
    deadline=time.monotonic()+7200
    while not W.wan14_installed():
        manifest=ROOT/'wan-download.json'
        if manifest.exists():
            m=json.loads(manifest.read_text())
            receipt['verified_files']=sum(bool(f['verified']) for f in m.get('files',[]))
            if m.get('status')=='error':raise RuntimeError('Model download: '+m.get('error','unknown error'))
        if time.monotonic()>deadline:raise RuntimeError('2h deadline waiting for verified weights')
        save();await asyncio.sleep(30)
    receipt['weights_verified']=True
    receipt['status']='waiting_for_idle_app';save()
    while any(j['status'] in ('running','queued','cancelling') for j in get('/api/jobs')['jobs']):
        if time.monotonic()>deadline:raise RuntimeError('Idle-app deadline')
        await asyncio.sleep(15)
    async with aiohttp.ClientSession() as session:
        for mode,seed in [('t2v',73045),('i2v',73046)]:
            form=aiohttp.FormData()
            fields={'prompt':'A medium close-up of a fictional adult woman with brown hair seated beside a window. She slowly turns toward the window, blinks once and smiles subtly. Natural skin pores, coherent facial anatomy, subtle breathing. Soft daylight from camera left. Fixed tripod, one continuous shot, no cuts.',
                    'engine':'wan14','preset':'draft','seconds':'3','aspect':'16:9','seed':str(seed),'upscale':'1080p','enhance':'0'}
            for k,v in fields.items():form.add_field(k,v)
            if mode=='i2v':form.add_field('images',(ROOT/'tests/i2v_reference.png').read_bytes(),filename='i2v_reference.png',content_type='image/png')
            else:form.add_field('unused',b'',filename='empty.png',content_type='image/png')
            async with session.post(BASE+'/api/generate',data=form) as response:
                payload=await response.json()
                if response.status!=200:raise RuntimeError(str(payload))
            job=payload['jobs'][0]
            receipt['jobs'].append(job)
            receipt['status']='rendering_'+mode;save()
            end=time.monotonic()+3600
            while time.monotonic()<end:
                job=get('/api/jobs/'+job['id'])
                receipt['jobs'][-1]=job
                receipt['telemetry'].append({'at':time.time(),'job':job['id'],**HW.telemetry()})
                save()
                if job['status'] not in ('queued','running','cancelling'):break
                await asyncio.sleep(15)
            else:raise RuntimeError('1h observation deadline; existing render NOT requeued/cancelled')
            if job['status']!='done':raise RuntimeError('Render failed: '+str(job.get('error',job['status'])))
            subprocess.run([str(ROOT/'.venv/bin/python'),str(ROOT/'tests/inspect_video.py'),job['output'],str(ROOT/'evidence'/('wan14-'+mode))],check=True,timeout=120)
    receipt['status']='rendered_and_decoded_visual_review_pending'
    receipt['finished']=time.time();save()
    print(json.dumps({'status':receipt['status'],'jobs':[{k:j.get(k) for k in ('id','status','output','duration_s','probe')} for j in receipt['jobs']]},indent=2),flush=True)

try:asyncio.run(main())
except Exception as exc:
    receipt['status']='error';receipt['error']=str(exc);save();raise
