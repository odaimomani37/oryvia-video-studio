#!/usr/bin/env python3
"""Download Apache-2.0 Wan2.2 A14B Q8 weights; resume and verify HF LFS SHA256.
Three bounded concurrent transfers; no gated repo or credentials.
"""
import concurrent.futures
import hashlib
import json
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = Path.home() / "Documents/comfy/ComfyUI/models/unet"
MANIFEST = ROOT / "wan-download.json"
previous = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
manifest = {"status": "running", "started": previous.get("started", time.time()), "files": []}
lock = threading.Lock()
for mode in ("T2V", "I2V"):
    repo = f"QuantStack/Wan2.2-{mode}-A14B-GGUF"
    with urllib.request.urlopen(f"https://huggingface.co/api/models/{repo}?blobs=true", timeout=30) as r:
        info = json.load(r)
    for f in info["siblings"]:
        name = f["rfilename"]
        if name.endswith("Q8_0.gguf"):
            old = next((x for x in previous.get("files", []) if x["name"] == Path(name).name and x["sha256"] == f["lfs"]["sha256"]), {})
            manifest["files"].append({"repo": repo, "revision": info["sha"], "source": name, "name": Path(name).name,
                "size": f["lfs"]["size"], "sha256": f["lfs"]["sha256"], "verified": old.get("verified", False)})

def save():
    tmp = MANIFEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2))
    tmp.replace(MANIFEST)

save()

def transfer(item):
    target = OUT / item["name"]
    control = target.with_name(target.name + ".aria2")
    url = f"https://huggingface.co/{item['repo']}/resolve/{item['revision']}/{item['source']}"
    if not target.exists() or target.stat().st_size != item["size"] or control.exists():
        item["verified"] = False
        with lock:
            save()
        with (ROOT / (item["name"] + ".download.log")).open("a") as log:
            subprocess.run(["/opt/homebrew/bin/aria2c", "--continue=true", "--max-connection-per-server=8", "--split=8",
                "--min-split-size=20M", "--max-tries=4", "--retry-wait=3", "--file-allocation=none", "--summary-interval=0",
                "--show-console-readout=false", "--console-log-level=warn", "--auto-file-renaming=false",
                "--dir", str(OUT), "--out", item["name"], url], check=True, stdout=log, stderr=subprocess.STDOUT, timeout=14400)
    if not item["verified"]:
        h = hashlib.sha256()
        with target.open("rb") as f:
            for block in iter(lambda: f.read(16 * 1024 * 1024), b""):
                h.update(block)
        actual = h.hexdigest()
        if control.exists() or target.stat().st_size != item["size"] or actual != item["sha256"]:
            raise RuntimeError(f"Checksum mismatch: {target}")
        item["verified"] = True
    with lock:
        save()
    print("VERIFIED", target.name, item["size"], item["sha256"], flush=True)

caf = subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(transfer, manifest["files"]))
    manifest["status"], manifest["finished"] = "complete", time.time()
    save()
    print("COMPLETE", len(manifest["files"]), "verified weights", flush=True)
except Exception as exc:
    manifest["status"], manifest["error"] = "error", str(exc)
    save()
    raise
finally:
    caf.terminate()
