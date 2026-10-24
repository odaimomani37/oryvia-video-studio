#!/usr/bin/env python3
"""Verify the saved 5-second maximum default with a new real scene."""
import asyncio,json
from pathlib import Path
import aiohttp
ROOT=Path(__file__).resolve().parents[1]
async def main():
    form=aiohttp.FormData()
    prompt=('A medium shot of a fictional adult man in his thirties with short dark hair and a neatly trimmed beard, '
        'wearing a plain navy cotton shirt, seated at a wooden table next to a large window. '
        'His left hand rests relaxed on the table with five natural fingers visible, his right hand remains in his lap. '
        'He slowly turns his head a little toward the window and gives a small spontaneous smile. '
        'He blinks briefly once and continues breathing with subtle shoulder movement. '
        'Soft overcast daylight enters from camera left, stable exposure, natural skin texture and beard detail. '
        'The camera stays fixed at eye level, 50mm lens with both eyes in focus. '
        'Quiet room ambience, no speech, no music, no text. One continuous five-second shot, no cuts.')
    for k,v in {'prompt':prompt,'engine':'ltx','preset':'max','seconds':'5','aspect':'16:9','seed':'73048','enhance':'0','upscale':'1080p'}.items():form.add_field(k,v)
    form.add_field('unused',b'',filename='empty.png')
    async with aiohttp.ClientSession() as s:
        async with s.post('http://127.0.0.1:8890/api/generate',data=form) as r:
            data=await r.json()
            assert r.status==200,data
    (ROOT/'evidence/default5-submission.json').write_text(json.dumps(data,indent=2))
    print(data['jobs'][0]['id'],flush=True)
asyncio.run(main())
