#!/usr/bin/env python3
"""Submit two real, short Wan 5B tests through the installed application's API."""
import asyncio
import json
from pathlib import Path
import aiohttp

ROOT=Path(__file__).resolve().parents[1]
PROMPT=("A medium close-up of a fictional adult woman with brown hair beside a window. "
        "She slowly turns her head a little toward the soft daylight and gives a restrained smile. "
        "One short natural blink, subtle breathing, consistent skin and facial anatomy. "
        "A steady tripod camera, natural light from camera left, quiet room. One continuous shot, no cuts.")

async def main():
    receipts=[]
    async with aiohttp.ClientSession() as s:
        for mode,seed in [('t2v',73043),('i2v',73044)]:
            form=aiohttp.FormData()
            for k,v in {'prompt':PROMPT,'engine':'wan5','preset':'draft','seconds':'3','aspect':'16:9',
                        'seed':str(seed),'upscale':'1080p','enhance':'0'}.items():
                form.add_field(k,v)
            if mode=='i2v':
                form.add_field('images',(ROOT/'tests/i2v_reference.png').read_bytes(),filename='i2v_reference.png',content_type='image/png')
            else:
                form.add_field('unused',b'',filename='empty.png',content_type='image/png')
            async with s.post('http://127.0.0.1:8890/api/generate',data=form) as r:
                data=await r.json()
                if r.status != 200:
                    raise RuntimeError(data)
            job=data['jobs'][0]
            receipts.append({'mode':mode,'id':job['id'],'seed':seed,'status':job['status']})
    (ROOT/'evidence/wan5-submissions.json').write_text(json.dumps(receipts,indent=2))
    print(json.dumps(receipts,indent=2))

asyncio.run(main())
