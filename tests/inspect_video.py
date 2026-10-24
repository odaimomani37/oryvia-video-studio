#!/usr/bin/env python3
"""Decode every frame and create consecutive-frame contact sheets for human QA.
Reports are technical observations, never an identity/quality PASS.
"""
import json
import math
import subprocess
import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

video = Path(sys.argv[1])
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)]))
vs = next(s for s in probe["streams"] if s["codec_type"] == "video")
r = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(video), "-vf", "scale=384:-2", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True)
w = 384
h = round(int(vs["height"]) * w / int(vs["width"]) / 2) * 2
frames = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, h, w, 3)
changes = np.abs(frames[1:].astype(np.int16) - frames[:-1].astype(np.int16)).mean(axis=(1,2,3))
means = frames.mean(axis=(1,2,3))
for start in range(0, len(frames), 24):
    selection = frames[start:start+24]
    thumbw=320; thumbh=round(h*thumbw/w)
    sheet = Image.new("RGB",(6*thumbw,4*(thumbh+22)),"#171923")
    draw = ImageDraw.Draw(sheet)
    for idx, frame in enumerate(selection):
        x,y=(idx%6)*thumbw,(idx//6)*(thumbh+22)
        sheet.paste(Image.fromarray(frame).resize((thumbw,thumbh)),(x,y))
        draw.text((x+6,y+thumbh+3),f"Frame {start+idx} / {(start+idx)/24:.3f}s",fill="white")
    sheet.save(out / f"frames_{start:03d}_{start+len(selection)-1:03d}.jpg",quality=94)
report={"video":str(video),"probe":probe,"decoded_frames":len(frames),"mean_luma_min":float(means.min()),"mean_luma_max":float(means.max()),
        "consecutive_mean_abs_difference_min":float(changes.min()),"consecutive_mean_abs_difference_max":float(changes.max()),
        "consecutive_mean_abs_difference_mean":float(changes.mean()),"identical_frame_pairs":int((changes==0).sum()),
        "review":"All frames decoded and placed in consecutive contact sheets. Not a guarantee of anatomical/identity fidelity."}
(out / "qa.json").write_text(json.dumps(report,indent=2))
print(json.dumps({k:v for k,v in report.items() if k!='probe'},indent=2))
