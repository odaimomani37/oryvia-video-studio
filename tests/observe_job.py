#!/usr/bin/env python3
"""Wait for one real app job with bounded telemetry, no requeue."""
import json
import sys
import time
import urllib.request
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "backend"))
import hardware
jid = sys.argv[1]
record = {"id": jid, "samples": []}
out = root / f"verify-{jid}.json"
end = time.monotonic() + 3600
while time.monotonic() < end:
    with urllib.request.urlopen("http://127.0.0.1:8890/api/jobs/" + jid, timeout=15) as r:
        job = json.load(r)
    record["job"] = job
    record["samples"].append({"at": time.time(), **hardware.telemetry()})
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    if job["status"] not in ("queued", "running", "cancelling"):
        print(json.dumps(job, indent=2, ensure_ascii=False), flush=True)
        sys.exit(0 if job["status"] == "done" else 1)
    time.sleep(15)
raise SystemExit("One-hour observer deadline. Render was not cancelled or requeued.")
