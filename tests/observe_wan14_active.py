#!/usr/bin/env python3
"""Wait for active Wan 14B job 7a4e559a9e16 to finish, then inspect frames."""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:8890'
jid = '7a4e559a9e16'

end = time.monotonic() + 7200
while time.monotonic() < end:
    try:
        with urllib.request.urlopen(f"{BASE}/api/jobs/{jid}", timeout=15) as r:
            job = json.load(r)
    except Exception as e:
        time.sleep(10)
        continue

    print(f"Status: {job['status']}, phase: {job.get('phase')}, step: {job.get('step')}", flush=True)
    if job['status'] not in ('queued', 'running', 'cancelling'):
        if job['status'] == 'done' and job.get('output'):
            out_dir = ROOT / 'evidence/wan14-t2v'
            subprocess.run([str(ROOT / '.venv/bin/python'), str(ROOT / 'tests/inspect_video.py'),
                            job['output'], str(out_dir)], check=True, timeout=180)
            print("DECODED AND INSPECTED", flush=True)
        sys.exit(0 if job['status'] == 'done' else 1)
    time.sleep(15)

sys.exit(2)
