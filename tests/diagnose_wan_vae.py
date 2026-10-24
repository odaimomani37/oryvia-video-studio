#!/usr/bin/env python3
"""Isolate Wan5 VAE correctness via real local image roundtrip; no diffusion."""
import json,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
HOST='http://127.0.0.1:8188'
COMFY=Path.home()/'Documents/comfy/ComfyUI'
name='ovs_wan_vae_roundtrip.png'
from PIL import Image
with Image.open(ROOT/'tests/i2v_reference.png') as im:
    im.resize((384,224)).save(COMFY/'input'/name)
def request(path,data=None):
    r=urllib.request.Request(HOST+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(r,timeout=30) as f:return json.load(f)
q=request('/queue');assert not q['queue_running'] and not q['queue_pending'],q
wf={'image':{'class_type':'LoadImage','inputs':{'image':name}},
    'vae':{'class_type':'VAELoader','inputs':{'vae_name':'wan2.2_vae.safetensors'}},
    'encode':{'class_type':'VAEEncode','inputs':{'pixels':['image',0],'vae':['vae',0]}},
    'decode':{'class_type':'VAEDecode','inputs':{'samples':['encode',0],'vae':['vae',0]}},
    'save':{'class_type':'SaveImage','inputs':{'images':['decode',0],'filename_prefix':'OVS/wan5_vae_roundtrip'}}}
r=request('/prompt',{'prompt':wf});print('SUBMIT',r,flush=True);pid=r['prompt_id']
end=time.monotonic()+180
while time.monotonic()<end:
    h=request('/history/'+pid)
    if pid in h:
        (ROOT/'evidence/wan-vae-roundtrip.json').write_text(json.dumps(h[pid],indent=2))
        print(json.dumps(h[pid]['outputs'],indent=2));print('STATUS',h[pid]['status']);break
    time.sleep(3)
else:raise SystemExit('Roundtrip timeout; no requeue')
