#!/usr/bin/env python3
"""Bounded real render observer. Does not enqueue or cancel jobs."""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "backend"))
import hardware
out = root / "render-verification.json"
record = {"started": time.time(), "samples": [], "jobs": []}
end = time.monotonic() + 3600
while time.monotonic() < end:
    with urllib.request.urlopen("http://127.0.0.1:8890/api/jobs", timeout=15) as r:
        jobs = json.load(r)["jobs"]
    record["jobs"] = jobs
    record["samples"].append({"at": time.time(), **hardware.telemetry(),
        "active": [{"id": j["id"], "phase": j["phase"], "step": j.get("step")} for j in jobs if j["status"] in ("running", "cancelling")]})
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    if jobs and all(j["status"] not in ("running", "queued", "cancelling") for j in jobs):
        print(json.dumps({"jobs": [{k:j.get(k) for k in ("id","status","output","error","duration_s","meta","probe")} for j in jobs],
                          "peak_gpu": max((s.get("gpu") or 0) for s in record["samples"])}, indent=2), flush=True)
        sys.exit(0 if all(j["status"] == "done" for j in jobs) else 1)
    time.sleep(15)
raise SystemExit("Observer reached 1-hour deadline; existing render NOT requeued or cancelled")
