#!/usr/bin/env python3
"""Finish the non-rendering export/UI/state checks after Wan acceptance is idle.
Never marks unreviewed generated frames as quality-approved.
"""
import asyncio
import json
import time
from pathlib import Path
import aiohttp
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:8890'

async def main():
    async with aiohttp.ClientSession() as session:
        async with session.get(BASE+'/api/jobs') as r:data=await r.json()
        assert not data['current'],'Do not maintenance while render active'
        # HEIF real encode+upload+normalise (no diffusion; cancel while still preflight).
        import pillow_heif
        pillow_heif.register_heif_opener()
        path=ROOT/'tests/local-upload-test.heic'
        with Image.open(ROOT/'tests/i2v_reference.png') as im:im.resize((384,224)).save(path,format='HEIF')
        form=aiohttp.FormData()
        for k,v in {'engine':'ltx','preset':'draft','seconds':'3','aspect':'image','enhance':'0','prompt':'Local HEIC upload verification only.'}.items():form.add_field(k,v)
        form.add_field('images',path.read_bytes(),filename=path.name,content_type='application/octet-stream')
        async with session.post(BASE+'/api/generate',data=form) as response:
            result=await response.json();assert response.status==200,result
        jid=result['jobs'][0]['id']
        async with session.post(BASE+'/api/jobs/'+jid+'/cancel') as response:await response.read()
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            async with session.get(BASE+'/api/jobs/'+jid) as response:job=await response.json()
            if job['status']=='cancelled':break
            await asyncio.sleep(1)
        else:raise RuntimeError('HEIC test cancellation incomplete')
        normalized=Path(job['images'][0]);assert normalized.suffix=='.png' and normalized.exists()
        with Image.open(normalized) as im:assert im.size==(384,224)
        receipt={'heif_job':jid,'status':job['status'],'normalized_png':str(normalized),'size':[384,224]}
        (ROOT/'evidence/heif-upload.json').write_text(json.dumps(receipt,indent=2))
        print(json.dumps(receipt,indent=2))
asyncio.run(main())
