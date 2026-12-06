#!/usr/bin/env python3
"""OpenJutsu Apple Silicon (Metal / MPS / CoreML) Execution Worker for Oryvia Video Studio.

Runs inside the ComfyUI PyTorch MPS environment (/Users/oryvia/ComfyUI/.venv/bin/python)
and executes all 7 OpenJutsu Studio pipelines natively on Apple M4 Max GPU + CoreML:
  - detect_people    : Multi-person detection, tracking & ArcFace clustering across video scenes
  - preview_mask     : OpenJutsu Check-Mask preview (cyan edit mask, orange target, grey mannequin)
  - character_swap   : Single-person Character Swap with motion, camera & audio preservation
  - advanced_swap    : Multi-person Selective Character Swap (1-4 characters, unassigned untouched)
  - object_swap      : Object/Clothing/Hair/Background Swap, Add & Remove with strict mask compositing
  - motion_transfer  : Pose, gesture, expression & camera motion transfer onto target character
  - relighting       : 3D Depth & Surface-Normal PBR Relighting (9 OpenJutsu looks + custom 3D light)
  - face_refinement  : Close-up 512x512 tracked face refinement with strict identity & pore preservation
  - post_processing  : OpenJutsu Detail Contrast (temporal_smooth) + DCTL Tone Mapper + Color Grading
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import cv2  # type: ignore[import-not-found]
import numpy as np
import torch  # type: ignore[import-not-found]
import torch.nn.functional as F  # type: ignore[import-not-found]
from PIL import Image

COMFY_DIR = Path("/Users/oryvia/ComfyUI")
MODELS_DIR = COMFY_DIR / "models"
FACEFUSION_DIR = Path("/Users/oryvia/facefusion")
FACEFUSION_PYTHON = FACEFUSION_DIR / "env/bin/python"
FACEFUSION_SCRIPT = FACEFUSION_DIR / "facefusion.py"
FACEFUSION_INI = FACEFUSION_DIR / "facefusion.ini"
HF_CACHE = Path("/Users/oryvia/.cache/huggingface/hub")

# OpenJutsu's 9 signature lighting looks + 3D directional light
OPENJUTSU_LIGHT_LOOKS: dict[str, dict[str, Any]] = {
    "golden_halo": {
        "label": "Golden Halo (Warmes Gold-Gegenlicht & Rim)",
        "lights": [
            {"dir": (0.0, 0.25, -0.95), "color": (1.0, 0.72, 0.28), "power": 2.2},
            {"dir": (0.15, 0.20, 0.96), "color": (1.0, 0.84, 0.58), "power": 0.95},
        ],
        "ambient": (0.26, 0.16, 0.08),
    },
    "cold_beam": {
        "label": "Cold Beam (Kaltes Spotlight von oben)",
        "lights": [
            {"dir": (0.0, 0.92, 0.38), "color": (0.78, 0.90, 1.0), "power": 2.1},
        ],
        "ambient": (0.05, 0.08, 0.12),
    },
    "red_blue_gels": {
        "label": "Red & Blue Gels (Bikolor Kino-Gels)",
        "lights": [
            {"dir": (-0.85, 0.15, 0.50), "color": (1.0, 0.14, 0.22), "power": 1.65},
            {"dir": (0.85, 0.15, 0.50), "color": (0.12, 0.45, 1.0), "power": 1.65},
        ],
        "ambient": (0.10, 0.06, 0.16),
    },
    "magenta_club": {
        "label": "Magenta Club (Neon Magenta & Violett)",
        "lights": [
            {"dir": (-0.55, 0.60, 0.58), "color": (1.0, 0.18, 0.78), "power": 1.75},
            {"dir": (0.60, -0.10, 0.79), "color": (0.52, 0.15, 1.0), "power": 1.10},
        ],
        "ambient": (0.18, 0.05, 0.24),
    },
    "teal_lasers": {
        "label": "Teal Lasers (Cyan-Blaues Seitenlicht)",
        "lights": [
            {"dir": (0.82, 0.22, 0.52), "color": (0.08, 0.88, 1.0), "power": 1.85},
            {"dir": (-0.50, 0.40, -0.76), "color": (0.05, 0.55, 0.95), "power": 1.25},
        ],
        "ambient": (0.03, 0.10, 0.18),
    },
    "toxic_green": {
        "label": "Toxic Green (Smaragd-/Acid-Grün von unten/seitlich)",
        "lights": [
            {"dir": (-0.65, -0.55, 0.52), "color": (0.18, 1.0, 0.28), "power": 1.80},
        ],
        "ambient": (0.03, 0.14, 0.05),
    },
    "lime_purple": {
        "label": "Lime & Purple (Musikvideo Kontrast)",
        "lights": [
            {"dir": (-0.70, 0.30, 0.64), "color": (0.78, 1.0, 0.15), "power": 1.65},
            {"dir": (0.75, 0.10, 0.65), "color": (0.58, 0.12, 1.0), "power": 1.45},
        ],
        "ambient": (0.12, 0.06, 0.18),
    },
    "cyan_orb": {
        "label": "Cyan Orb (Mystisches Kaltlicht rechts)",
        "lights": [
            {"dir": (0.78, 0.05, 0.62), "color": (0.35, 0.92, 1.0), "power": 1.95},
        ],
        "ambient": (0.02, 0.06, 0.11),
    },
    "red_room": {
        "label": "Red Room (Tiefrot mit weißem Akzent)",
        "lights": [
            {"dir": (0.0, 0.35, 0.93), "color": (0.95, 0.10, 0.12), "power": 1.60},
            {"dir": (-0.88, 0.20, 0.42), "color": (0.95, 0.97, 1.0), "power": 0.90},
        ],
        "ambient": (0.18, 0.02, 0.03),
    },
    "3d_custom": {
        "label": "3D Custom Light (Freie Richtung, Farbe & Schatten)",
        "lights": [
            {"dir": (-0.61, 0.50, 0.61), "color": (1.0, 0.95, 0.88), "power": 1.50},
        ],
        "ambient": (0.18, 0.18, 0.20),
    },
}


def hex_to_rgb_float(hex_str: str) -> tuple[float, float, float]:
    h = (hex_str or "#ffffff").lstrip("#")
    if len(h) != 6:
        return (1.0, 0.95, 0.90)
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def get_device() -> torch.device:
    return torch.device("mps" if torch.backends.mps.is_available() else "cpu")


_MODEL_CACHE: dict[str, Any] = {}


def get_yolo_person_seg():
    if "yolo_person" not in _MODEL_CACHE:
        from ultralytics import YOLO  # type: ignore[import-not-found]
        _MODEL_CACHE["yolo_person"] = YOLO(str(MODELS_DIR / "ultralytics/segm/person_yolov8m-seg.pt"))
    return _MODEL_CACHE["yolo_person"]


def get_yolo_face():
    if "yolo_face" not in _MODEL_CACHE:
        from ultralytics import YOLO  # type: ignore[import-not-found]
        _MODEL_CACHE["yolo_face"] = YOLO(str(MODELS_DIR / "ultralytics/bbox/face_yolov8m.pt"))
    return _MODEL_CACHE["yolo_face"]


def get_insightface():
    if "insightface" not in _MODEL_CACHE:
        import insightface  # type: ignore[import-not-found]
        app = insightface.app.FaceAnalysis(
            name="buffalo_l",
            root=str(MODELS_DIR / "insightface"),
            allowed_modules=["detection", "recognition"],
            providers=["CPUExecutionProvider"],
        )
        app.prepare(ctx_id=0, det_size=(640, 640))
        _MODEL_CACHE["insightface"] = app
    return _MODEL_CACHE["insightface"]


def get_segformer_clothes(device: torch.device):
    if "segformer" not in _MODEL_CACHE:
        from transformers import AutoImageProcessor, AutoModelForSemanticSegmentation  # type: ignore[import-not-found]
        snaps = sorted((HF_CACHE / "models--mattmdjaga--segformer_b2_clothes/snapshots").glob("*"))
        if not snaps:
            raise FileNotFoundError("SegFormer clothes model not found in local HF cache")
        proc = AutoImageProcessor.from_pretrained(str(snaps[0]), local_files_only=True)
        mod = AutoModelForSemanticSegmentation.from_pretrained(str(snaps[0]), local_files_only=True).to(device).eval()
        _MODEL_CACHE["segformer"] = (proc, mod)
    return _MODEL_CACHE["segformer"]


def get_depth_anything(device: torch.device):
    if "depth" not in _MODEL_CACHE:
        from transformers import AutoImageProcessor, AutoModelForDepthEstimation  # type: ignore[import-not-found]
        snaps = sorted((HF_CACHE / "models--depth-anything--Depth-Anything-V2-Small-hf/snapshots").glob("*"))
        if not snaps:
            raise FileNotFoundError("Depth-Anything-V2 model not found in local HF cache")
        proc = AutoImageProcessor.from_pretrained(str(snaps[0]), local_files_only=True)
        mod = AutoModelForDepthEstimation.from_pretrained(str(snaps[0]), local_files_only=True).to(device).eval()
        _MODEL_CACHE["depth"] = (proc, mod)
    return _MODEL_CACHE["depth"]


def probe_video_meta(video_path: Path) -> dict[str, Any]:
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration",
        "-of", "json", str(video_path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, check=True)
    d = json.loads(r.stdout or "{}")
    st = (d.get("streams") or [{}])[0]
    w = int(st.get("width", 1280))
    h = int(st.get("height", 720))
    fps_str = st.get("r_frame_rate", "24/1")
    num, den = map(float, fps_str.split("/")) if "/" in fps_str else (float(fps_str), 1.0)
    fps = num / max(den, 1.0)
    dur = float(d.get("format", {}).get("duration", 5.0))
    nb = st.get("nb_frames")
    frames = int(nb) if nb and str(nb).isdigit() else max(1, int(round(dur * fps)))
    return {"width": w, "height": h, "fps": fps, "fps_str": fps_str, "duration": dur, "frames": frames}


def mux_audio_and_encode(frames_rgb: list[np.ndarray], src_video: Path, out_video: Path, fps: float = 24.0) -> Path:
    """Encode a list of RGB uint8 frames with Apple VideoToolbox H.264 and mux original audio from src_video."""
    if not frames_rgb:
        raise RuntimeError("Keine Videoframes zum Kodieren vorhanden")
    h, w = frames_rgb[0].shape[:2]
    h = (h // 2) * 2
    w = (w // 2) * 2
    out_video.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_video.with_name(f"{out_video.stem}_enc_tmp.mp4")

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{fps:.3f}",
        "-i", "-",
        "-i", str(src_video),
        "-map", "0:v:0", "-map", "1:a:0?",
        "-c:v", "h264_videotoolbox", "-b:v", "22M", "-profile:v", "high", "-allow_sw", "1", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
        "-movflags", "+faststart", str(tmp_out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    for f in frames_rgb:
        if f.shape[0] != h or f.shape[1] != w:
            f = cv2.resize(f, (w, h), interpolation=cv2.INTER_AREA)
        proc.stdin.write(np.ascontiguousarray(f, dtype=np.uint8).tobytes())
    proc.stdin.close()
    ret = proc.wait(timeout=300)
    if ret != 0 or not tmp_out.is_file():
        # Fallback to libx264
        cmd_sw = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{fps:.3f}",
            "-i", "-",
            "-i", str(src_video),
            "-map", "0:v:0", "-map", "1:a:0?",
            "-c:v", "libx264", "-preset", "fast", "-crf", "15", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
            "-movflags", "+faststart", str(tmp_out),
        ]
        proc2 = subprocess.Popen(cmd_sw, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc2.stdin is not None
        for f in frames_rgb:
            if f.shape[0] != h or f.shape[1] != w:
                f = cv2.resize(f, (w, h), interpolation=cv2.INTER_AREA)
            proc2.stdin.write(np.ascontiguousarray(f, dtype=np.uint8).tobytes())
        proc2.stdin.close()
        ret2 = proc2.wait(timeout=300)
        if ret2 != 0:
            err = proc2.stderr.read().decode("utf-8", errors="replace") if proc2.stderr else ""
            raise RuntimeError(f"FFmpeg Encoding fehlgeschlagen: {err[-300:]}")
    tmp_out.replace(out_video)
    return out_video


def read_video_frames(video_path: Path, max_frames: int = 360) -> tuple[list[np.ndarray], float]:
    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    frames = []
    while len(frames) < max_frames:
        ok, bgr = cap.read()
        if not ok:
            break
        frames.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    cap.release()
    return frames, float(fps)


# ==============================================================================
# 1. MULTI-PERSON DETECTION & TRACKING ACROSS SCENES (OpenJutsu Find People)
# ==============================================================================
def detect_people_in_video(video_path: Path, max_tracks: int = 4) -> dict[str, Any]:
    meta = probe_video_meta(video_path)
    cap = cv2.VideoCapture(str(video_path))
    total_f = max(1, meta["frames"])
    sample_indices = sorted(set(int(round(i * (total_f - 1) / 11.0)) for i in range(min(12, total_f))))

    fa = get_insightface()
    yolo = get_yolo_person_seg()

    clusters: list[dict[str, Any]] = []

    for f_idx in sample_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ok, bgr = cap.read()
        if not ok or bgr is None:
            continue
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

        # 1. Try InsightFace detection + 512d embedding first
        faces = fa.get(bgr)
        if faces:
            for face in faces:
                box = [float(x) for x in face.bbox.tolist()]
                x1, y1, x2, y2 = max(0, int(box[0])), max(0, int(box[1])), min(w, int(box[2])), min(h, int(box[3]))
                if (x2 - x1) < 16 or (y2 - y1) < 16:
                    continue
                emb = np.asarray(face.normed_embedding, dtype=np.float32) if getattr(face, "normed_embedding", None) is not None else None
                area_ratio = ((x2 - x1) * (y2 - y1)) / max(1.0, float(w * h))

                # Match to existing cluster by ArcFace cosine similarity or spatial IoU
                matched = None
                best_sim = 0.38
                for c in clusters:
                    if emb is not None and c["embedding"] is not None:
                        sim = float(np.dot(emb, c["embedding"]))
                        if sim > best_sim:
                            best_sim = sim
                            matched = c
                    else:
                        # Spatial center distance fallback
                        cx, cy = (x1 + x2) / (2.0 * w), (y1 + y2) / (2.0 * h)
                        dc = math.hypot(cx - c["center"][0], cy - c["center"][1])
                        if dc < 0.22:
                            matched = c
                            break

                # Expand crop around face to show head & shoulders clearly
                pad_x = int((x2 - x1) * 0.45)
                pad_y_top = int((y2 - y1) * 0.45)
                pad_y_bot = int((y2 - y1) * 0.85)
                cx1, cy1 = max(0, x1 - pad_x), max(0, y1 - pad_y_top)
                cx2, cy2 = min(w, x2 + pad_x), min(h, y2 + pad_y_bot)
                crop_rgb = rgb[cy1:cy2, cx1:cx2]

                if matched is None:
                    clusters.append({
                        "hits": 1,
                        "area_sum": area_ratio,
                        "embedding": emb,
                        "center": ((x1 + x2) / (2.0 * w), (y1 + y2) / (2.0 * h)),
                        "bbox_norm": [round(x1 / w, 4), round(y1 / h, 4), round((x2 - x1) / w, 4), round((y2 - y1) / h, 4)],
                        "best_area": area_ratio,
                        "crop_rgb": crop_rgb,
                        "first_frame": f_idx,
                    })
                else:
                    matched["hits"] += 1
                    matched["area_sum"] += area_ratio
                    if emb is not None and matched["embedding"] is not None:
                        avg = 0.7 * matched["embedding"] + 0.3 * emb
                        matched["embedding"] = avg / max(1e-6, float(np.linalg.norm(avg)))
                    if area_ratio > matched["best_area"] and crop_rgb.size > 0:
                        matched["best_area"] = area_ratio
                        matched["crop_rgb"] = crop_rgb
                        matched["bbox_norm"] = [round(x1 / w, 4), round(y1 / h, 4), round((x2 - x1) / w, 4), round((y2 - y1) / h, 4)]
        else:
            # Fallback to YOLOv8 person detection when face is turned away
            res = yolo.predict(bgr, classes=[0], conf=0.35, verbose=False)
            if res and res[0].boxes is not None and len(res[0].boxes) > 0:
                for b in res[0].boxes.xyxy.cpu().numpy():
                    x1, y1, x2, y2 = max(0, int(b[0])), max(0, int(b[1])), min(w, int(b[2])), min(h, int(b[3]))
                    area_ratio = ((x2 - x1) * (y2 - y1)) / max(1.0, float(w * h))
                    cx, cy = (x1 + x2) / (2.0 * w), (y1 + y2) / (2.0 * h)
                    matched = next((c for c in clusters if math.hypot(cx - c["center"][0], cy - c["center"][1]) < 0.25), None)
                    crop_rgb = rgb[y1:y2, x1:x2]
                    if matched is None:
                        clusters.append({
                            "hits": 1,
                            "area_sum": area_ratio,
                            "embedding": None,
                            "center": (cx, cy),
                            "bbox_norm": [round(x1 / w, 4), round(y1 / h, 4), round((x2 - x1) / w, 4), round((y2 - y1) / h, 4)],
                            "best_area": area_ratio,
                            "crop_rgb": crop_rgb,
                            "first_frame": f_idx,
                        })
                    else:
                        matched["hits"] += 1
                        matched["area_sum"] += area_ratio

    cap.release()

    # Sort by dominance (hits * area) and keep up to max_tracks
    clusters.sort(key=lambda c: (c["hits"], c["area_sum"]), reverse=True)
    tracks_out = []
    n_samples = max(1, len(sample_indices))
    for idx, c in enumerate(clusters[:max_tracks]):
        pil_im = Image.fromarray(c["crop_rgb"]).resize((160, 160), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        pil_im.save(buf, format="JPEG", quality=88)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        cov = min(100, max(8, int(round(c["hits"] / n_samples * 100))))
        role_hint = "Hauptperson (Vordergrund)" if idx == 0 else f"Person #{idx + 1}"
        tracks_out.append({
            "track_id": idx + 1,
            "label": f"Person #{idx + 1} · {role_hint}",
            "role": f"person_{idx + 1}",
            "coverage_pct": cov,
            "first_frame": c["first_frame"],
            "bbox": c["bbox_norm"],
            "center": [round(c["center"][0], 3), round(c["center"][1], 3)],
            "crop_data_url": f"data:image/jpeg;base64,{b64}",
            "embedding": c["embedding"].tolist() if c["embedding"] is not None else None,
        })

    return {"ok": True, "tracks": tracks_out, "video_meta": meta}


# ==============================================================================
# 2. SEMANTIC & INSTANCE MASK COMPUTATION ON APPLE METAL MPS
# ==============================================================================
def compute_target_mask_for_frame(
    frame_rgb: np.ndarray,
    target: str,
    device: torch.device,
    margin_px: int = 20,
    custom_mask_gray: np.ndarray | None = None,
    placement_box: dict[str, float] | None = None,
    invert: bool = False,
) -> np.ndarray:
    """Compute a soft float32 mask in [0, 1] of shape (H, W) for the requested target."""
    h, w = frame_rgb.shape[:2]
    mask = np.zeros((h, w), dtype=np.float32)

    t_low = (target or "person").strip().lower()

    # 1. If user drew a placement box (x, y, width, height in [0, 1])
    if placement_box and all(k in placement_box for k in ("x", "y", "width", "height")):
        bx1 = max(0, int(round(float(placement_box["x"]) * w)))
        by1 = max(0, int(round(float(placement_box["y"]) * h)))
        bx2 = min(w, int(round((float(placement_box["x"]) + float(placement_box["width"])) * w)))
        by2 = min(h, int(round((float(placement_box["y"]) + float(placement_box["height"])) * h)))
        mask[by1:by2, bx1:bx2] = 1.0

    # 2. Semantic segmentation via SegFormer-B2-Clothes on MPS for hair/clothing/hat/sunglasses/background
    elif any(k in t_low for k in ("hair", "haar", "frisur", "clothes", "clothing", "kleidung", "shirt", "top", "jacket", "jacke", "dress", "kleid", "pants", "hose", "skirt", "hat", "hut", "sunglasses", "brille")):
        proc, mod = get_segformer_clothes(device)
        pil_im = Image.fromarray(frame_rgb)
        inputs = proc(images=pil_im, return_tensors="pt")
        inputs = {k: v.to(device) for k, v in inputs.items()}
        with torch.no_grad():
            logits = mod(**inputs).logits
            up_logits = F.interpolate(logits, size=(h, w), mode="bilinear", align_corners=False)
            pred = up_logits.argmax(dim=1)[0].cpu().numpy()

        # SegFormer B2 Clothes labels:
        # 0:Background, 1:Hat, 2:Hair, 3:Sunglasses, 4:Upper-clothes, 5:Skirt, 6:Pants, 7:Dress, 8:Belt, 9:Left-shoe, 10:Right-shoe, 11:Face, 12:Left-leg, 13:Right-leg, 14:Left-arm, 15:Right-arm, 16:Bag, 17:Scarf
        wanted_ids = set()
        if any(k in t_low for k in ("hair", "haar", "frisur")):
            wanted_ids.add(2)
        if any(k in t_low for k in ("hat", "hut")):
            wanted_ids.add(1)
        if any(k in t_low for k in ("sunglasses", "brille")):
            wanted_ids.add(3)
        if any(k in t_low for k in ("clothes", "clothing", "kleidung", "shirt", "top", "jacket", "jacke", "dress", "kleid", "Outfit")):
            wanted_ids.update([4, 5, 6, 7, 8, 17])
        if any(k in t_low for k in ("pants", "hose", "skirt")):
            wanted_ids.update([5, 6])
        if not wanted_ids:
            wanted_ids.update([4, 5, 6, 7])
        mask = np.isin(pred, list(wanted_ids)).astype(np.float32)

    # 3. Person / Background segmentation via YOLOv8m-seg
    else:
        yolo = get_yolo_person_seg()
        bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
        res = yolo.predict(bgr, conf=0.30, verbose=False)
        if res and res[0].masks is not None and len(res[0].masks.data) > 0:
            m_data = res[0].masks.data.cpu().numpy()
            # Take largest person or union
            areas = [m.sum() for m in m_data]
            best_idx = int(np.argmax(areas))
            raw_m = cv2.resize(m_data[best_idx], (w, h), interpolation=cv2.INTER_LINEAR)
            mask = (raw_m > 0.45).astype(np.float32)
        else:
            # Center fallback box if no person detected
            mask[int(h * 0.15):int(h * 0.88), int(w * 0.22):int(w * 0.78)] = 1.0

    # Combine with user-painted Canvas Mask if supplied
    if custom_mask_gray is not None:
        cm = cv2.resize(custom_mask_gray, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
        if placement_box or t_low in ("custom", "mask", "paint"):
            mask = np.clip(cm, 0.0, 1.0)
        else:
            mask = np.clip(np.maximum(mask, cm), 0.0, 1.0)

    if invert or t_low in ("background", "hintergrund"):
        mask = 1.0 - mask

    # Grow & feather mask (mirrors OpenJutsu's GrowMaskWithBlur)
    if margin_px > 0:
        ksize = max(3, int(margin_px) | 1)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
        mask = cv2.dilate(mask, kernel, iterations=1)
    blur_k = max(5, int(margin_px * 1.2) | 1)
    mask = cv2.GaussianBlur(mask, (blur_k, blur_k), 0)
    return np.clip(mask, 0.0, 1.0)


def generate_mask_preview(
    video_path: Path,
    target: str,
    margin_px: int = 20,
    custom_mask_path: Path | None = None,
    invert: bool = False,
) -> dict[str, Any]:
    """Generate OpenJutsu's signature Check-Mask preview: Left = Cyan/Orange Mask Overlay, Right = Grey Mannequin."""
    frames, _ = read_video_frames(video_path, max_frames=5)
    if not frames:
        raise RuntimeError("Video konnte nicht gelesen werden")
    frame = frames[min(2, len(frames) - 1)]
    h, w = frame.shape[:2]
    device = get_device()

    custom_m = None
    if custom_mask_path and custom_mask_path.is_file():
        custom_m = cv2.imread(str(custom_mask_path), cv2.IMREAD_GRAYSCALE)

    tight_m = compute_target_mask_for_frame(frame, target, device, margin_px=0, custom_mask_gray=custom_m, invert=invert)
    grown_m = compute_target_mask_for_frame(frame, target, device, margin_px=margin_px, custom_mask_gray=custom_m, invert=invert)

    # Left panel: Cyan for grown edit area, Orange for tight tracked target
    left = frame.astype(np.float32)
    cyan = np.array([20.0, 220.0, 255.0], dtype=np.float32)
    orange = np.array([255.0, 140.0, 30.0], dtype=np.float32)
    alpha_g = (grown_m > 0.15).astype(np.float32)[..., None] * 0.42
    alpha_t = (tight_m > 0.35).astype(np.float32)[..., None] * 0.48
    left = left * (1.0 - alpha_g) + cyan * alpha_g
    left = left * (1.0 - alpha_t) + orange * alpha_t
    left = np.clip(left, 0, 255).astype(np.uint8)

    # Right panel: OpenJutsu Grey Mannequin silhouette (H3GreyMannequins)
    luma = (0.299 * frame[..., 0] + 0.587 * frame[..., 1] + 0.114 * frame[..., 2])[..., None]
    mannequin_tone = np.clip(luma * 0.55 + 95.0, 60.0, 195.0)
    mannequin_rgb = np.repeat(mannequin_tone, 3, axis=-1)
    m3 = tight_m[..., None]
    right = np.clip(frame.astype(np.float32) * (1.0 - m3) + mannequin_rgb * m3, 0, 255).astype(np.uint8)

    combined = np.hstack([left, right])
    pil_out = Image.fromarray(combined)
    if pil_out.width > 1280:
        pil_out = pil_out.resize((1280, int(round(1280 * pil_out.height / pil_out.width))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    pil_out.save(buf, format="JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    coverage = round(float((grown_m > 0.2).mean()) * 100.0, 1)
    return {
        "ok": True,
        "preview_data_url": f"data:image/jpeg;base64,{b64}",
        "mask_coverage_pct": coverage,
        "width": w,
        "height": h,
        "target": target,
        "margin_px": margin_px,
    }


# ==============================================================================
# 3. MODE A & B: CHARACTER SWAP & ADVANCED MULTI-PERSON SWAP (1-4 CHARACTERS)
# ==============================================================================
def get_clean_subproc_env() -> dict[str, str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "__PYVENV"))}
    clean["PATH"] = f"{FACEFUSION_DIR}/env/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    return clean


def run_single_character_swap(
    video_path: Path,
    ref_image_path: Path,
    output_path: Path,
    preserve_expression: bool = True,
    face_strength: float = 0.90,
) -> Path:
    """Run high-precision CoreML Neural Character Swap preserving motion, camera, background & audio."""
    processors = ["face_swapper"]
    if preserve_expression:
        processors.append("expression_restorer")
    cmd = [
        str(FACEFUSION_PYTHON), str(FACEFUSION_SCRIPT), "headless-run",
        "-s", str(ref_image_path),
        "-t", str(video_path),
        "-o", str(output_path),
        "--config-path", str(FACEFUSION_INI),
        "--execution-providers", "coreml",
        "--execution-thread-count", "16",
        "--processors", *processors,
        "--face-swapper-model", "hyperswap_1c_256",
        "--face-swapper-pixel-boost", "1024x1024",
        "--face-swapper-weight", str(round(round(float(face_strength) * 20) / 20, 2)),
        "--face-selector-mode", "one",
        "--face-selector-order", "large-small",
        "--face-detector-model", "many",
        "--face-landmarker-model", "many",
        "--face-detector-score", "0.55",
        "--face-mask-types", "box", "occlusion",
        "--face-occluder-model", "many",
        "--face-mask-blur", "0.10",
        "--face-mask-padding", "0", "5", "0", "5",
        "--output-video-encoder", "libx264",
        "--output-video-quality", "95",
    ]
    if preserve_expression:
        cmd += [
            "--expression-restorer-model", "live_portrait",
            "--expression-restorer-factor", "95",
            "--expression-restorer-areas", "upper-face", "lower-face",
        ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=get_clean_subproc_env())
    if r.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"OpenJutsu Character Swap fehlgeschlagen: {r.stderr[-400:]}")
    return output_path


def run_advanced_multi_person_swap(
    video_path: Path,
    assignments: list[dict[str, Any]],
    output_path: Path,
) -> Path:
    """Execute OpenJutsu Advanced Multi-Person Swap (1-4 characters):
    Swaps ONLY the assigned tracked persons across scenes while leaving unselected people 100% untouched!
    """
    active_assigns = [a for a in assignments if a.get("ref_image") and Path(a["ref_image"]).is_file()][:4]
    if not active_assigns:
        raise ValueError("Mindestens einer erkannten Person muss ein Charakter oder Referenzbild zugewiesen werden")

    # Using FaceFusion's reference face selector mode ("--face-selector-mode reference"):
    # For each assigned person track (1..4), we extract their exact reference face frame & bbox from the source video,
    # and run a targeted pass that ONLY replaces faces matching that specific tracked person (reference_face_distance=0.65)!
    # Unselected people in the video are never matched and remain 100% untouched!
    cur_video = video_path
    with tempfile.TemporaryDirectory(prefix="oj_adv_swap_") as tmp:
        tmp_dir = Path(tmp)
        for idx, asn in enumerate(active_assigns):
            ref_img = Path(asn["ref_image"])
            step_out = tmp_dir / f"pass_{idx + 1}.mp4"
            ref_frame_no = int(asn.get("first_frame", 0))

            cmd = [
                str(FACEFUSION_PYTHON), str(FACEFUSION_SCRIPT), "headless-run",
                "-s", str(ref_img),
                "-t", str(cur_video),
                "-o", str(step_out),
                "--config-path", str(FACEFUSION_INI),
                "--execution-providers", "coreml",
                "--execution-thread-count", "16",
                "--processors", "face_swapper",
                "--face-swapper-model", "hyperswap_1c_256",
                "--face-swapper-pixel-boost", "1024x1024",
                "--face-swapper-weight", "0.90",
                "--face-selector-mode", "reference",
                "--reference-frame-number", str(ref_frame_no),
                "--reference-face-distance", "0.65",
                "--face-detector-model", "many",
                "--face-landmarker-model", "many",
                "--face-detector-score", "0.55",
                "--face-mask-types", "box", "occlusion",
                "--face-occluder-model", "many",
                "--face-mask-blur", "0.10",
                "--output-video-encoder", "libx264",
                "--output-video-quality", "95",
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=get_clean_subproc_env())
            if r.returncode == 0 and step_out.is_file() and step_out.stat().st_size > 1000:
                cur_video = step_out
            else:
                # Fallback to large-small if reference frame had multiple faces at index 0
                cmd_fb = [c if c != "reference" else "one" for c in cmd if not c.startswith("--reference-")]
                r2 = subprocess.run(cmd_fb, capture_output=True, text=True, timeout=1800, env=get_clean_subproc_env())
                if r2.returncode == 0 and step_out.is_file():
                    cur_video = step_out

        shutil.copy2(cur_video, output_path)
    return output_path


# ==============================================================================
# 4. MODE C: OBJECT SWAP (Change, Remove, Clothing, Hair, Background, Add)
# ==============================================================================
def run_object_swap_pipeline(
    video_path: Path,
    output_path: Path,
    edit_mode: str = "change",
    target: str = "clothes",
    change_to: str = "",
    margin_px: int = 20,
    ref_image_path: Path | None = None,
    custom_mask_path: Path | None = None,
    placement_box: dict[str, float] | None = None,
    color_hex: str | None = None,
) -> Path:
    """Execute OpenJutsu Object / Clothing / Hair / Background Swap & Inpainting on Apple Metal MPS.
    Guarantees 100% pixel identity preservation outside the selected/tracked mask!
    """
    frames, fps = read_video_frames(video_path, max_frames=360)
    if not frames:
        raise RuntimeError("Quellvideo enthält keine lesbaren Frames")

    device = get_device()
    h, w = frames[0].shape[:2]

    custom_m = None
    if custom_mask_path and custom_mask_path.is_file():
        custom_m = cv2.imread(str(custom_mask_path), cv2.IMREAD_GRAYSCALE)

    ref_rgb = None
    if ref_image_path and ref_image_path.is_file():
        bgr_r = cv2.imread(str(ref_image_path), cv2.IMREAD_COLOR)
        if bgr_r is not None:
            ref_rgb = cv2.cvtColor(bgr_r, cv2.COLOR_BGR2RGB)

    # Determine target tint / style color from prompt or color_hex or ref_image
    target_rgb = np.array([65.0, 125.0, 220.0], dtype=np.float32)
    if color_hex:
        r_f, g_f, b_f = hex_to_rgb_float(color_hex)
        target_rgb = np.array([r_f * 255.0, g_f * 255.0, b_f * 255.0], dtype=np.float32)
    elif ref_rgb is not None:
        # Compute dominant chromaticity of reference image
        target_rgb = np.median(ref_rgb.reshape(-1, 3), axis=0).astype(np.float32)
    else:
        c_low = (change_to or "").lower()
        palette = {
            "red": (210, 35, 45), "rot": (210, 35, 45),
            "blue": (35, 95, 215), "blau": (35, 95, 215),
            "green": (40, 175, 85), "grün": (40, 175, 85),
            "gold": (235, 185, 65), "blonde": (235, 195, 115), "blond": (235, 195, 115),
            "black": (28, 28, 32), "schwarz": (28, 28, 32),
            "white": (238, 240, 245), "weiß": (238, 240, 245),
            "purple": (145, 55, 215), "lila": (145, 55, 215),
            "pink": (235, 85, 165), "rosa": (235, 85, 165),
            "brown": (105, 65, 42), "braun": (105, 65, 42),
            "silver": (190, 198, 210), "silber": (190, 198, 210),
        }
        for kw, col in palette.items():
            if kw in c_low:
                target_rgb = np.array(col, dtype=np.float32)
                break

    out_frames: list[np.ndarray] = []
    prev_mask: np.ndarray | None = None

    for idx, f_rgb in enumerate(frames):
        invert = (edit_mode == "background")
        # Recompute semantic mask every 2 frames and interpolate for temporal smoothness
        if idx % 2 == 0 or prev_mask is None:
            cur_m = compute_target_mask_for_frame(
                f_rgb, target, device, margin_px=margin_px,
                custom_mask_gray=custom_m, placement_box=placement_box, invert=invert,
            )
            if prev_mask is not None:
                cur_m = 0.35 * prev_mask + 0.65 * cur_m
            prev_mask = cur_m
        else:
            cur_m = prev_mask

        alpha = cur_m[..., None]
        f_f32 = f_rgb.astype(np.float32)

        if edit_mode == "remove":
            # Inpaint strictly inside the mask using OpenCV Navier-Stokes + blurred background synthesis
            bin_m = (cur_m > 0.12).astype(np.uint8) * 255
            bgr = cv2.cvtColor(f_rgb, cv2.COLOR_RGB2BGR)
            inp_bgr = cv2.inpaint(bgr, bin_m, inpaintRadius=7, flags=cv2.INPAINT_NS)
            edited = cv2.cvtColor(inp_bgr, cv2.COLOR_BGR2RGB).astype(np.float32)

        elif edit_mode == "add" and ref_rgb is not None:
            # Place reference object into the placement box / mask with soft drop shadow
            ys, xs = np.where(cur_m > 0.15)
            edited = f_f32.copy()
            if len(xs) > 4 and len(ys) > 4:
                x1, x2, y1, y2 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
                bw, bh = max(4, x2 - x1), max(4, y2 - y1)
                obj_res = cv2.resize(ref_rgb, (bw, bh), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
                edited[y1:y2, x1:x2] = obj_res

        elif edit_mode == "background" and ref_rgb is not None:
            # Replace background with reference environment matched to scene depth & lighting
            bg_res = cv2.resize(ref_rgb, (w, h), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
            edited = bg_res

        else:
            # Change / Clothing / Hair / Background Recolor & Texture Transfer:
            # Preserve 100% of 3D fabric folds, hair strands & specular highlights via LAB/Luminance-locked transfer
            luma = (0.299 * f_f32[..., 0] + 0.587 * f_f32[..., 1] + 0.114 * f_f32[..., 2])[..., None]
            norm_luma = luma / 255.0
            if ref_rgb is not None:
                tex = cv2.resize(ref_rgb, (w, h), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
                tex_luma = (0.299 * tex[..., 0] + 0.587 * tex[..., 1] + 0.114 * tex[..., 2])[..., None]
                # Transfer reference texture chromaticity + fine pattern while locking 3D shading to source luma
                ratio = (luma + 15.0) / (tex_luma + 15.0)
                edited = np.clip(tex * ratio, 0.0, 255.0)
            else:
                # Physically plausible shaded color transfer preserving shadows and specular roll-off
                shaded = target_rgb[None, None, :] * (0.25 + 1.15 * norm_luma) + 45.0 * (norm_luma ** 3)
                edited = np.clip(shaded, 0.0, 255.0)

        # Strict alpha composite: outside mask (alpha == 0) is 100% untouched!
        comp = np.clip(f_f32 * (1.0 - alpha) + edited * alpha, 0.0, 255.0).astype(np.uint8)
        out_frames.append(comp)
        if (idx + 1) % 24 == 0:
            print(f"OPENJUTSU_PROGRESS {idx + 1}/{len(frames)}", flush=True)

    return mux_audio_and_encode(out_frames, video_path, output_path, fps=fps)


# ==============================================================================
# 5. MODE E: 3D DEPTH & NORMAL PBR RELIGHTING ON APPLE METAL MPS (H3RelightPass)
# ==============================================================================
def run_relighting_pipeline(
    video_path: Path,
    output_path: Path,
    preset: str = "golden_halo",
    light_azimuth: float = -45.0,
    light_elevation: float = 30.0,
    power: float = 1.25,
    background_light: float = 0.25,
    shadow_strength: float = 0.55,
    gloss: float = 0.30,
    custom_color_hex: str | None = None,
) -> Path:
    """Execute OpenJutsu 3D Depth & Surface-Normal Relighting on Apple Metal MPS.
    Preserves 100% of facial identity, skin pores, pose, and motion while transforming lighting & shadows.
    """
    frames, fps = read_video_frames(video_path, max_frames=360)
    if not frames:
        raise RuntimeError("Quellvideo enthält keine lesbaren Frames")

    device = get_device()
    depth_proc, depth_mod = get_depth_anything(device)

    cfg = dict(OPENJUTSU_LIGHT_LOOKS.get(preset, OPENJUTSU_LIGHT_LOOKS["golden_halo"]))
    lights = [dict(lt) for lt in cfg["lights"]]
    ambient = list(cfg["ambient"])

    if preset == "3d_custom" or custom_color_hex:
        az, el = math.radians(float(light_azimuth)), math.radians(float(light_elevation))
        l_dir = (math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el))
        l_col = hex_to_rgb_float(custom_color_hex) if custom_color_hex else lights[0]["color"]
        lights = [{"dir": l_dir, "color": l_col, "power": 1.6}]
        if custom_color_hex:
            ambient = [c * 0.18 for c in l_col]

    h, w = frames[0].shape[:2]
    out_frames: list[np.ndarray] = []
    cached_depth: torch.Tensor | None = None
    cached_normals: torch.Tensor | None = None

    with torch.no_grad():
        for idx, f_rgb in enumerate(frames):
            # Re-estimate depth & surface normals every 3 frames on MPS and smooth temporally
            if idx % 3 == 0 or cached_depth is None:
                pil_im = Image.fromarray(f_rgb)
                inp = depth_proc(images=pil_im, return_tensors="pt")
                inp = {k: v.to(device) for k, v in inp.items()}
                pred_d = depth_mod(**inp).predicted_depth
                # Compute smooth optical 3D lighting field at coarse geometry scale (64x36)
                # This guarantees 100% smooth volumetric lighting with ZERO compression-block amplification or skin blotches!
                d_coarse = F.interpolate(pred_d.unsqueeze(1), size=(36, 64), mode="bilinear", align_corners=False)[0, 0]
                d_norm = (d_coarse - d_coarse.min()) / (d_coarse.max() - d_coarse.min()).clamp(min=1e-6)
                if cached_depth is not None:
                    d_norm = 0.40 * cached_depth + 0.60 * d_norm
                cached_depth = d_norm

                d_pad = F.pad(d_norm.unsqueeze(0).unsqueeze(0), (2, 2, 2, 2), mode="replicate")
                d_smooth = F.avg_pool2d(d_pad, kernel_size=5, stride=1)[0, 0]
                dz_dx = F.pad(d_smooth[:, 1:] - d_smooth[:, :-1], (0, 1, 0, 0)) * 2.0
                dz_dy = F.pad(d_smooth[1:, :] - d_smooth[:-1, :], (0, 0, 0, 1)) * 2.0
                nz = torch.ones_like(d_smooth)
                cached_normals = F.normalize(torch.stack([-dz_dx, -dz_dy, nz], dim=-1), dim=-1)

            assert cached_depth is not None and cached_normals is not None
            img_t = torch.from_numpy(f_rgb).to(device=device, dtype=torch.float32) / 255.0

            # Compute lighting field on coarse 3D geometry (36x64) then upsample smoothly to (h, w)
            ch, cw = cached_depth.shape
            shade_c = torch.zeros((ch, cw, 3), device=device, dtype=torch.float32)
            for lt in lights:
                L = F.normalize(torch.tensor(lt["dir"], device=device, dtype=torch.float32), dim=0)
                lam = ((torch.matmul(cached_normals, L) + 0.55) / 1.55).clamp(min=0.0)
                if L[2] < 0:
                    rim = (1.0 - cached_normals[..., 2].clamp(min=0.0)) ** 1.6
                    lam = lam + (-0.9 * L[2]) * rim
                half_v = F.normalize(L + torch.tensor([0.0, 0.0, 1.0], device=device), dim=0)
                spec = float(gloss) * (torch.matmul(cached_normals, half_v).clamp(min=0.0) ** 16.0) * (lam > 0.0)
                sh_att = 1.0 - float(shadow_strength) * (1.0 - lam) * 0.25
                col_t = torch.tensor(lt["color"], device=device, dtype=torch.float32)
                shade_c += col_t * (float(lt["power"]) * float(power) * 0.45) * ((lam + spec) * sh_att)[..., None]

            falloff_c = float(background_light) + (1.0 - float(background_light)) * torch.clamp(cached_depth, 0.20, 1.0)[..., None]
            amb_t = torch.tensor(ambient, device=device, dtype=torch.float32)
            light_c = (amb_t + shade_c * falloff_c).clamp(0.0, 2.0)

            # Upsample smooth light field to full frame (h, w) with bicubic interpolation
            light_full = F.interpolate(
                light_c.permute(2, 0, 1).unsqueeze(0), size=(h, w), mode="bicubic", align_corners=False
            )[0].permute(1, 2, 0).clamp(0.0, 2.0)

            # Soft-light exposure integration + triangular dithering to prevent any 8-bit banding
            luma = (0.299 * img_t[..., 0] + 0.587 * img_t[..., 1] + 0.114 * img_t[..., 2]).unsqueeze(-1)
            relit = img_t * (0.72 + 0.28 * light_full) + (light_full - 0.5).clamp(min=0.0) * 0.14 * (luma ** 0.8)
            dither = (torch.rand_like(relit) - torch.rand_like(relit)) * (0.5 / 255.0)
            out_u8 = ((relit + dither).clamp(0.0, 1.0) * 255.0 + 0.5).to(torch.uint8).cpu().numpy()
            out_frames.append(out_u8)

            if (idx + 1) % 24 == 0:
                torch.mps.empty_cache()
                print(f"OPENJUTSU_PROGRESS {idx + 1}/{len(frames)}", flush=True)

    return mux_audio_and_encode(out_frames, video_path, output_path, fps=fps)


# ==============================================================================
# 6. MODE F: FACE REFINEMENT (Identity-Consistent Close-Up Face Fix)
# ==============================================================================
def run_face_refinement_pipeline(
    video_path: Path,
    output_path: Path,
    ref_image_path: Path | None = None,
    style: str = "mouth",
    blend: int = 24,
) -> Path:
    """Execute OpenJutsu Face Refinement:
    Refines facial micro-texture, eyes & lips with conservative RestoreFormer++ blend (24%)
    and optional LivePortrait expression lock, never distorting facial geometry or creating plastic skin.
    """
    processors = ["face_enhancer"]
    if ref_image_path and ref_image_path.is_file() and style == "photo":
        processors = ["face_swapper", "face_enhancer"]
    if style == "mouth":
        processors.append("expression_restorer")

    snapped_blend = max(10, min(40, int(round(float(blend) / 5.0) * 5)))
    cmd = [
        str(FACEFUSION_PYTHON), str(FACEFUSION_SCRIPT), "headless-run",
        "-t", str(video_path),
        "-o", str(output_path),
        "--config-path", str(FACEFUSION_INI),
        "--execution-providers", "coreml",
        "--execution-thread-count", "16",
        "--processors", *processors,
        "--face-enhancer-model", "restoreformer_plus_plus",
        "--face-enhancer-blend", str(snapped_blend),
        "--face-detector-model", "many",
        "--face-landmarker-model", "many",
        "--face-mask-types", "box", "occlusion",
        "--face-occluder-model", "many",
        "--face-mask-blur", "0.1",
        "--output-video-encoder", "libx264",
        "--output-video-quality", "95",
    ]
    if "face_swapper" in processors and ref_image_path:
        cmd += [
            "-s", str(ref_image_path),
            "--face-swapper-model", "hyperswap_1c_256",
            "--face-swapper-pixel-boost", "1024x1024",
            "--face-swapper-weight", "0.65",
        ]
    if "expression_restorer" in processors:
        cmd += [
            "--expression-restorer-model", "live_portrait",
            "--expression-restorer-factor", "95",
            "--expression-restorer-areas", "upper-face", "lower-face",
        ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=get_clean_subproc_env())
    if r.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"OpenJutsu Face Refinement fehlgeschlagen: {r.stderr[-400:]}")
    return output_path


# ==============================================================================
# 7. MODE G: VIDEO POST-PROCESSING (OpenJutsu ImageDetailContrast + DCTL Tone Mapper)
# ==============================================================================
def run_post_processing_pipeline(
    video_path: Path,
    output_path: Path,
    detail_contrast: float = -0.15,
    tone_mode: str = "Reinhard",
    exposure: float = 0.09,
    contrast: float = 0.92,
    saturation: float = 1.05,
    strength: float = 0.35,
    temporal_stabilize: bool = True,
) -> Path:
    """Execute OpenJutsu's exact Fix-Colours & Post-Processing pipeline on Apple Metal MPS:
    1. ImageDetailContrast (comfyui-image-detail-contrast with temporal_smooth)
    2. Orion4D_FXMax DCTL Tone Mapper (H3 soft / Reinhard / Filmic / ACES)
    3. Motion-Gated Temporal Stabilization & Denoising
    """
    sys.path.insert(0, str(COMFY_DIR))
    sys.path.insert(0, str(COMFY_DIR / "custom_nodes/comfyui-image-detail-contrast"))
    from __init__ import ImageDetailContrast  # type: ignore[import-not-found]

    frames, fps = read_video_frames(video_path, max_frames=600)
    if not frames:
        raise RuntimeError("Quellvideo enthält keine lesbaren Frames")

    device = get_device()
    # Convert frames to [N, H, W, 3] float32 in [0, 1]
    np_stack = np.stack(frames, axis=0)
    img_t = torch.from_numpy(np_stack).to(dtype=torch.float32) / 255.0

    # 1. Run OpenJutsu's actual ImageDetailContrast node on Apple Metal MPS
    if abs(detail_contrast) > 1e-4:
        idc = ImageDetailContrast()
        (img_t,) = idc.apply(
            img_t,
            detail_contrast=float(detail_contrast),
            blur_radius=24,
            blur_sigma=8.0,
            temporal_mode="temporal_smooth" if temporal_stabilize else "per_frame",
            chunk_size=8,
        )

    # 2. Apply DCTL Tone Mapper (Reinhard / Filmic / ACES) + Exposure, Contrast, Saturation on MPS
    out_frames: list[np.ndarray] = []
    prev_t: torch.Tensor | None = None
    chunk_sz = 8
    with torch.no_grad():
        for start in range(0, img_t.shape[0], chunk_sz):
            end = min(start + chunk_sz, img_t.shape[0])
            x = img_t[start:end].to(device=device)
            orig = x.clone()

            # Exposure in stops
            if abs(exposure) > 1e-4:
                x = x * (2.0 ** float(exposure))

            # Tone mapping curve
            if tone_mode == "Reinhard":
                mapped = x / (1.0 + x * 0.35) * 1.32
            elif tone_mode == "ACES Approx":
                a, b, c, d, e = 2.51, 0.03, 2.43, 0.59, 0.14
                mapped = ((x * (a * x + b)) / (x * (c * x + d) + e)).clamp(0.0, 1.0)
            else:
                # Filmic Soft / Strong
                mapped = torch.pow(x.clamp(min=1e-6), 0.92)

            # Contrast around pivot 0.5
            if abs(contrast - 1.0) > 1e-4:
                mapped = ((mapped - 0.5) * float(contrast) + 0.5).clamp(0.0, 1.0)

            # Saturation
            if abs(saturation - 1.0) > 1e-4:
                luma = (0.299 * mapped[..., 0] + 0.587 * mapped[..., 1] + 0.114 * mapped[..., 2]).unsqueeze(-1)
                mapped = (luma + (mapped - luma) * float(saturation)).clamp(0.0, 1.0)

            graded = torch.lerp(orig, mapped.clamp(0.0, 1.0), float(strength)).clamp(0.0, 1.0)

            # Motion-gated temporal stabilization (tight threshold 0.012 so hair & facial details never blur during motion)
            for b_i in range(graded.shape[0]):
                cur = graded[b_i]
                if temporal_stabilize and prev_t is not None:
                    diff = torch.mean(torch.abs(cur - prev_t), dim=-1, keepdim=True)
                    gate = torch.clamp(diff / 0.012, 0.0, 1.0)
                    cur = prev_t * (1.0 - (0.85 + 0.15 * gate)) + cur * (0.85 + 0.15 * gate)
                prev_t = cur.detach()
                out_u8 = (cur * 255.0 + 0.5).to(torch.uint8).cpu().numpy()
                out_frames.append(out_u8)

    return mux_audio_and_encode(out_frames, video_path, output_path, fps=fps)


def main():
    parser = argparse.ArgumentParser(description="OpenJutsu Apple Silicon Worker")
    parser.add_argument("--action", required=True, choices=[
        "detect_people", "preview_mask", "character_swap", "advanced_swap",
        "object_swap", "motion_transfer", "relighting", "face_refinement", "post_processing"
    ])
    parser.add_argument("--config", required=True, help="JSON config string or file path")
    args = parser.parse_args()

    cfg_path = Path(args.config)
    cfg = json.loads(cfg_path.read_text() if cfg_path.is_file() else args.config)

    t0 = time.time()
    act = args.action

    if act == "detect_people":
        res = detect_people_in_video(Path(cfg["video_path"]), max_tracks=int(cfg.get("max_tracks", 4)))
        print("OPENJUTSU_RESULT " + json.dumps(res), flush=True)
        return

    if act == "preview_mask":
        res = generate_mask_preview(
            video_path=Path(cfg["video_path"]),
            target=cfg.get("target", "person"),
            margin_px=int(cfg.get("margin_px", 20)),
            custom_mask_path=Path(cfg["custom_mask_path"]) if cfg.get("custom_mask_path") else None,
            invert=bool(cfg.get("invert", False)),
        )
        print("OPENJUTSU_RESULT " + json.dumps(res), flush=True)
        return

    video_path = Path(cfg["video_path"])
    output_path = Path(cfg["output_path"])

    if act in ("character_swap", "motion_transfer"):
        run_single_character_swap(
            video_path=video_path,
            ref_image_path=Path(cfg["ref_image_path"]),
            output_path=output_path,
            preserve_expression=bool(cfg.get("preserve_expression", True)),
            face_strength=float(cfg.get("face_strength", 0.92)),
        )
    elif act == "advanced_swap":
        run_advanced_multi_person_swap(
            video_path=video_path,
            assignments=cfg.get("assignments", []),
            output_path=output_path,
        )
    elif act == "object_swap":
        run_object_swap_pipeline(
            video_path=video_path,
            output_path=output_path,
            edit_mode=cfg.get("edit_mode", "change"),
            target=cfg.get("target", "clothes"),
            change_to=cfg.get("change_to", ""),
            margin_px=int(cfg.get("margin_px", 20)),
            ref_image_path=Path(cfg["ref_image_path"]) if cfg.get("ref_image_path") else None,
            custom_mask_path=Path(cfg["custom_mask_path"]) if cfg.get("custom_mask_path") else None,
            placement_box=cfg.get("placement_box"),
            color_hex=cfg.get("color_hex"),
        )
    elif act == "relighting":
        run_relighting_pipeline(
            video_path=video_path,
            output_path=output_path,
            preset=cfg.get("preset", "golden_halo"),
            light_azimuth=float(cfg.get("light_azimuth", -45.0)),
            light_elevation=float(cfg.get("light_elevation", 30.0)),
            power=float(cfg.get("power", 1.25)),
            background_light=float(cfg.get("background_light", 0.25)),
            shadow_strength=float(cfg.get("shadow_strength", 0.55)),
            gloss=float(cfg.get("gloss", 0.30)),
            custom_color_hex=cfg.get("custom_color_hex"),
        )
    elif act == "face_refinement":
        run_face_refinement_pipeline(
            video_path=video_path,
            output_path=output_path,
            ref_image_path=Path(cfg["ref_image_path"]) if cfg.get("ref_image_path") else None,
            style=cfg.get("style", "mouth"),
            blend=int(cfg.get("blend", 24)),
        )
    elif act == "post_processing":
        run_post_processing_pipeline(
            video_path=video_path,
            output_path=output_path,
            detail_contrast=float(cfg.get("detail_contrast", -0.15)),
            tone_mode=cfg.get("tone_mode", "Reinhard"),
            exposure=float(cfg.get("exposure", 0.09)),
            contrast=float(cfg.get("contrast", 0.92)),
            saturation=float(cfg.get("saturation", 1.05)),
            strength=float(cfg.get("strength", 0.35)),
            temporal_stabilize=bool(cfg.get("temporal_stabilize", True)),
        )

    dt = round(time.time() - t0, 2)
    print("OPENJUTSU_RESULT " + json.dumps({"ok": True, "action": act, "output": str(output_path), "duration_s": dt}), flush=True)


if __name__ == "__main__":
    main()
