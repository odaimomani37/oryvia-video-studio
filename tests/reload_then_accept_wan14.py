#!/usr/bin/env python3
"""Load final reviewed graph after active render ends, then bounded A14B tests.
Never stops ComfyUI or somebody else's render. App backend restart only when idle.
"""
import json,os,signal,subprocess,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BASE='http://127.0.0.1:8890'
receipt={'status':'waiting_for_idle','events':[]}
path=ROOT/'evidence/reload-final-graphs.json'
def save():path.write_text(json.dumps(receipt,indent=2))
def get(p):
    with urllib.request.urlopen(BASE+p,timeout=15) as r:return json.load(r)
try:
    save();end=time.monotonic()+1200
    while time.monotonic()<end:
        d=get('/api/jobs')
        if not any(j['status'] in ('running','queued','cancelling') for j in d['jobs']):break
        time.sleep(10)
    else:raise RuntimeError('20min idle deadline: no restart performed')
    ids=subprocess.check_output(['/usr/sbin/lsof','-t','-iTCP:8890','-sTCP:LISTEN'],text=True).split()
    assert len(ids)==1,ids
    pid=int(ids[0]);cmd=subprocess.check_output(['/bin/ps','-p',str(pid),'-o','command='],text=True)
    assert 'oryvia-video-studio/backend/server.py' in cmd,cmd
    os.kill(pid,signal.SIGTERM)
    time.sleep(2)
    subprocess.run(['osascript','-e','tell application "Oryvia Video Studio" to quit'],check=True)
    subprocess.run(['open','-a','/Applications/Oryvia Video Studio.app'],check=True)
    end=time.monotonic()+40
    while time.monotonic()<end:
        try:
            config=get('/api/config')
            if config['app']=='Oryvia Video Studio':break
        except OSError:time.sleep(1)
    else:raise RuntimeError('App restart failed')
    receipt['status']='backend_reloaded';receipt['events'].append({'at':time.time(),'event':'idle backend reloaded; final Wan task noise boundary code loaded'})
    save()
    subprocess.run([str(ROOT/'.venv/bin/python'),str(ROOT/'tests/accept_wan14.py')],check=True,timeout=14400)
    receipt['status']='acceptance_returned';receipt['finished']=time.time();save()
except Exception as exc:
    receipt['status']='error';receipt['error']=str(exc);save();raise
