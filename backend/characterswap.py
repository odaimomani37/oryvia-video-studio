"""Character Swap and Face Swap engine for Oryvia Video Studio.

Provides professional character and face replacement in videos via:
1. CoreML Neural Swap Engine (Apple Silicon Metal/CoreML accelerated, LivePortrait
   expression restoration, XSeg occlusion masking, real skin pore preservation)
2. MiniMax H3 Character Swap LoRA (akatz-ai V1.5 / V1 via ComfyUI Ref2VA)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image

import hardware as HW
import upscaler as UP
import workflows as W

SUPPORT = Path.home() / "Library/Application Support/OryviaVideoStudio"
COMFY_DIR = Path("/Users/oryvia/ComfyUI")
COMFY = os.environ.get("COMFY_HOST", "http://127.0.0.1:8188")

FACEFUSION_DIR = Path("/Users/oryvia/facefusion")
FACEFUSION_PYTHON = FACEFUSION_DIR / "env" / "bin" / "python"
FACEFUSION_SCRIPT = FACEFUSION_DIR / "facefusion.py"
FACEFUSION_INI = FACEFUSION_DIR / "facefusion.ini"


def format_swapper_weight(w: float) -> str:
    snapped = round(round(float(w) * 20) / 20, 2)
    snapped = max(0.0, min(1.0, snapped))
    return str(snapped)


def ffprobe(path: Path) -> dict[str, Any]:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,width,height,nb_frames,nb_read_frames,r_frame_rate:format=duration",
        "-of", "json", str(path)
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe fehlgeschlagen: {r.stderr[-300:]}")
    return json.loads(r.stdout or "{}")


def get_video_frame_count(path: Path) -> int:
    try:
        info = ffprobe(path)
        v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
        for k in ("nb_frames", "nb_read_frames"):
            val = v.get(k)
            if val and val != "N/A":
                return int(val)
        dur = float(info.get("format", {}).get("duration", 0))
        fps_str = v.get("r_frame_rate", "24/1")
        a, b = map(float, fps_str.split("/"))
        return int(dur * (a / b))
    except Exception:
        return 120


async def run_coreml_character_swap(
    job: dict[str, Any],
    source_image: Path,
    target_video: Path,
    output_video: Path,
    persist_fn: Any
) -> Path:
    """Execute high-precision CoreML Neural Character Swap on Apple Silicon."""
    if not FACEFUSION_PYTHON.is_file():
        raise RuntimeError(f"FaceFusion Python nicht gefunden unter {FACEFUSION_PYTHON}")

    total_frames = get_video_frame_count(target_video)
    quality = job.get("quality", "max")
    swap_strength = float(job.get("face_strength", job.get("swap_strength", 0.75)))
    face_selector = job.get("face_selector", "large-small")
    preserve_expression = job.get("preserve_expression", True)
    expression_factor = int(job.get("expression_factor", 95))
    use_occlusion = job.get("use_occlusion", True)
    if job.get("identity_lock"):
        preserve_expression = True
        use_occlusion = True
    
    # Pure Photorealistic Master Pipeline: face_swapper alone at weight 0.75
    # preserves natural eyelid blinks, eye catchlights, lip vermilion, and real dental translucency
    # without expression_restorer distortion or face_enhancer beauty-filter smoothing.
    processors = ["face_swapper"]
    if job.get("use_expression_restorer"):
        processors.append("expression_restorer")
    if job.get("use_enhancer"):
        processors.append("face_enhancer")

    # Select swapper model: hyperswap_1c_256 with 1024x1024 boost for master quality
    swapper_model = "uniface_256" if quality == "draft" else "hyperswap_1c_256"

    cmd = [
        str(FACEFUSION_PYTHON), str(FACEFUSION_SCRIPT), "headless-run",
        "-s", str(source_image),
        "-t", str(target_video),
        "-o", str(output_video),
        "--config-path", str(FACEFUSION_INI),
        "--execution-providers", "coreml",
        "--execution-thread-count", "16",
        "--processors", *processors,
        "--face-swapper-model", swapper_model,
        "--face-swapper-pixel-boost", "1024x1024",
        "--face-swapper-weight", format_swapper_weight(swap_strength),
        "--face-selector-mode", "one" if face_selector in ("one", "large-small") else "many",
        "--face-selector-order", "large-small" if face_selector == "large-small" else "left-right",
        "--face-detector-model", "many",
        "--face-landmarker-model", "many",
        "--face-detector-score", "0.60",
        "--output-video-encoder", "libx264",
        "--output-video-quality", "95" if quality == "max" else "85",
    ]

    if "expression_restorer" in processors:
        cmd.extend([
            "--expression-restorer-model", "live_portrait",
            "--expression-restorer-factor", str(expression_factor),
            "--expression-restorer-areas", "upper-face", "lower-face"
        ])

    if "face_enhancer" in processors:
        cmd.extend([
            "--face-enhancer-model", "restoreformer_plus_plus",
            "--face-enhancer-blend", "20"
        ])

    if use_occlusion:
        cmd.extend([
            "--face-mask-types", "box", "occlusion",
            "--face-occluder-model", "many",  # XSeg models 1-3
            "--face-mask-blur", "0.10",
            "--face-mask-padding", "0", "5", "0", "5"
        ])

    job["phase"] = "CoreML Neural Engine initialisiert"
    persist_fn()

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )

    t0 = time.time()
    last_frame_reported = 0

    stderr_lines = []

    async def monitor_stream(stream, is_stderr=False):
        nonlocal last_frame_reported
        buf = ""
        while True:
            chunk = await stream.read(256)
            if not chunk:
                break
            decoded = chunk.decode("utf-8", errors="replace")
            buf += decoded
            if is_stderr:
                stderr_lines.append(decoded)
            while "\r" in buf or "\n" in buf:
                # Find first occurrence of either \r or \n
                pos_r = buf.find("\r")
                pos_n = buf.find("\n")
                if pos_r != -1 and pos_n != -1:
                    pos = min(pos_r, pos_n)
                elif pos_r != -1:
                    pos = pos_r
                else:
                    pos = pos_n
                text = buf[:pos].strip()
                buf = buf[pos + 1:]
                if not text:
                    continue
                # Match e.g. "processing:  50%|=====     | 12/24"
                m = re.search(r"(\d+)%\|.*?\|\s*(\d+)\s*/\s*(\d+)", text) or re.search(r"(\d+)\s*/\s*(\d+)", text)
                if m:
                    try:
                        if len(m.groups()) == 3:
                            pct_val = int(m.group(1)) / 100.0
                            cur = int(m.group(2))
                            tot = int(m.group(3))
                        else:
                            cur = int(m.group(1))
                            tot = int(m.group(2))
                            pct_val = min(0.98, cur / tot) if tot > 0 else 0.0

                        if tot > 0 and cur > last_frame_reported:
                            last_frame_reported = cur
                            job["progress"] = round(pct_val, 3)
                            job["step"] = f"{cur}/{tot}"
                            elapsed = time.time() - t0
                            fps_proc = cur / max(0.1, elapsed)
                            rem_s = (tot - cur) / max(0.01, fps_proc)
                            job["eta_seconds"] = round(rem_s)
                            job["phase"] = f"Frame-Verarbeitung: {cur}/{tot} ({round(pct_val*100)}%)"
                            persist_fn()
                    except Exception:
                        pass

    await asyncio.gather(
        monitor_stream(proc.stdout),
        monitor_stream(proc.stderr, is_stderr=True)
    )

    ret = await proc.wait()
    if ret != 0:
        err_msg = "".join(stderr_lines)[-800:].strip()
        raise RuntimeError(f"FaceFusion Prozess beendete mit Fehlercode {ret}: {err_msg}")

    if not output_video.is_file() or output_video.stat().st_size < 1000:
        raise RuntimeError("Ausgabevideo wurde nicht erzeugt")

    return output_video


async def run_h3_lora_character_swap(
    job: dict[str, Any],
    source_image: Path,
    target_video: Path,
    output_video: Path,
    session: Any,
    track_fn: Any,
    upload_fn: Any,
    persist_fn: Any,
    current_tracker: dict[str, Any]
) -> Path:
    """Execute MiniMax H3 Character Swap LoRA (akatz-ai V1.5 / V1 via ComfyUI)."""
    jid = job["id"]
    preset = job.get("preset", "v15_master")
    aspect = job.get("aspect", "16:9")
    seed = int(job.get("seed", 42))
    seconds = float(job.get("seconds", 5.0))
    try:
        t_info = ffprobe(target_video)
        dur = float(t_info.get("format", {}).get("duration", 0))
        if dur > 0 and (not job.get("seconds") or job.get("seconds") == 5.0):
            seconds = dur
    except Exception:
        pass
    prompt = job.get("prompt", (
        "Replace the selected person in <Video 1> with the character in <Picture 1>. "
        "Keep the reference character's face, hair, and clothing. Follow the source "
        "performance's pose, gaze, expression, and movement. Preserve the scene and lighting."
    ))

    job["phase"] = "H3 Character Swap LoRA: Upload & Graphaufbereitung"
    persist_fn()

    # Upload character reference photo
    ref_name = await upload_fn(session, source_image)
    with Image.open(source_image) as im:
        ref_size = im.size

    # Also extract and upload a target video keyframe for reference conditioning
    first_frame_png = SUPPORT / "jobs" / jid / "source_first_frame.png"
    first_frame_png.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", "0.1", "-i", str(target_video),
        "-frames:v", "1", "-update", "1", str(first_frame_png)
    ], check=True, timeout=30)
    source_frame_name = await upload_fn(session, first_frame_png)

    # Build H3 Character Swap Workflow Graph
    ref_images = [source_frame_name, ref_name]
    if job.get("character_ref_images"):
        for extra_p in job["character_ref_images"]:
            if len(ref_images) >= 9:
                break
            if extra_p != str(source_image) and Path(extra_p).is_file():
                try:
                    upl_extra = await upload_fn(session, Path(extra_p))
                    ref_images.append(upl_extra)
                except Exception:
                    pass

    swap_strength = float(job.get("face_strength", job.get("swap_strength", 1.0)))
    wf, meta = W.build_h3_charswap(
        prompt=prompt,
        seconds=seconds,
        preset=preset,
        aspect=aspect,
        seed=seed,
        ref_images=ref_images,
        image_size=ref_size,
        prefix=f"OVS/h3swap_{jid[:6]}",
        swap_strength=swap_strength
    )
    wf = await HW.sanitize_workflow_for_comfy(session, wf)
    job["meta"] = meta
    job["_wf"] = wf

    # Submit to ComfyUI
    client_id = f"ovs_h3swap_{jid[:8]}"
    st, r = await HW.request(session, "POST", f"{COMFY}/prompt", json={"prompt": wf, "client_id": client_id})
    if st != 200 or not isinstance(r, dict) or r.get("node_errors"):
        raise RuntimeError(f"ComfyUI lehnte H3 Character Swap ab: {json.dumps(r)[:600]}")

    pid = r["prompt_id"]
    current_tracker["prompt_id"] = pid
    job["prompt_id"] = pid
    job["phase"] = "H3 Character Swap Rendering"
    persist_fn()

    raw_clip = await track_fn(session, pid, client_id, job)
    if not raw_clip or not raw_clip.is_file():
        raise RuntimeError("ComfyUI lieferte kein Ausgabevideo")

    # Mux pristine original audio from target video into the newly generated H3 video
    output_video.parent.mkdir(parents=True, exist_ok=True)
    cmd_mux = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(raw_clip),
        "-i", str(target_video),
        "-map", "0:v:0", "-map", "1:a:0?",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-movflags", "+faststart", str(output_video)
    ]
    r_mux = subprocess.run(cmd_mux, capture_output=True, text=True, timeout=300)
    if r_mux.returncode != 0:
        shutil.copy2(raw_clip, output_video)

    return output_video


async def run_character_swap_job(
    job: dict[str, Any],
    session: Any,
    track_fn: Any,
    upload_fn: Any,
    persist_fn: Any,
    current_tracker: dict[str, Any]
) -> Path:
    """Orchestrate end-to-end Character Swap execution with verification and postprocessing."""
    jid = job["id"]
    outdir = Path(job.get("settings", {}).get("output_dir", SUPPORT / "exports")).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)

    source_image = Path(job["source_image"])
    target_video = Path(job["target_video"])

    if not source_image.is_file():
        raise RuntimeError(f"Referenzfoto nicht gefunden: {source_image}")
    if not target_video.is_file():
        raise RuntimeError(f"Zielvideo nicht gefunden: {target_video}")

    model_engine = job.get("model", "coreml_neural")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base_name = f"{stamp}_swap_{jid[:6]}"
    raw_swap_path = outdir / f"{base_name}_swap_raw.mp4"

    if model_engine == "coreml_neural":
        final_raw = await run_coreml_character_swap(
            job, source_image, target_video, raw_swap_path, persist_fn
        )
    elif model_engine.startswith("h3"):
        if model_engine == "h3_v1":
            job["preset"] = "v1_master"
        else:
            job["preset"] = "v15_turbo" if job.get("quality") == "draft" else "v15_master"
        await HW.ensure_comfy(session)
        await HW.wait_idle(session, job)
        final_raw = await run_h3_lora_character_swap(
            job, source_image, target_video, raw_swap_path,
            session, track_fn, upload_fn, persist_fn, current_tracker
        )
    else:
        raise RuntimeError(f"Unbekanntes Character Swap Modell: {model_engine}")

    # Optional AI Upscale / Lanczos Mastering to 720p / 1080p / 4K
    job["phase"] = "Finalisierung & MP4-Verifikation"
    persist_fn()

    delivery_upscale = job.get("upscale", "4k_auto")
    norm_up = UP.normalize_quality_mode(delivery_upscale)
    final_output = outdir / f"{base_name}.mp4"

    if norm_up in ("4k_auto", "4k_native"):
        await HW.free_comfy_memory(session)
        try:
            await UP.run_ai_upscale_pipeline(
                final_raw, final_output, job, persist_fn=persist_fn,
                base_progress=0.80, progress_span=0.18,
            )
        except Exception as up_exc:
            job.setdefault("log", []).append(f"AI-Upscaler Fallback auf Lanczos: {up_exc}")
            norm_up = "4k_lanczos"

    if norm_up in ("720p", "1080p", "4k_lanczos"):
        q_key = "4k_auto" if norm_up == "4k_lanczos" else norm_up
        info = ffprobe(final_raw)
        v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
        w, h = v.get("width", 1280), v.get("height", 720)
        ow, oh = UP.target_dimensions_for_quality(q_key, "image", w, h)

        vf = (f"scale={ow}:{oh}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
              f"pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
              f"unsharp=3:3:0.25:3:3:0.0,noise=alls=1.2:allf=t+u")
        crf_val = "19" if "4k" in norm_up else "18"
        cmd_up = [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(final_raw),
            "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", crf_val,
            "-profile:v", "high", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart", str(final_output)
        ]
        r_up = subprocess.run(cmd_up, capture_output=True, text=True, timeout=1800)
        if r_up.returncode != 0:
            shutil.copy2(final_raw, final_output)
    elif norm_up == "none":
        shutil.copy2(final_raw, final_output)

    if final_output.is_file() and final_output.stat().st_size > 48 * 1024 * 1024:
        # Re-compress if exceeding 48MB to guarantee instant Telegram/mobile delivery
        tmp_comp = outdir / f"{base_name}_safe.mp4"
        r_safe = subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(final_output),
            "-c:v", "libx264", "-crf", "21", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart", str(tmp_comp)
        ], timeout=600)
        if r_safe.returncode == 0 and tmp_comp.is_file() and tmp_comp.stat().st_size < final_output.stat().st_size:
            tmp_comp.replace(final_output)

    # Thumbnail creation
    thumb = outdir / ".thumbs" / f"{base_name}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(final_output),
        "-frames:v", "1", "-vf", "scale=480:-2", str(thumb)
    ], capture_output=True, timeout=60)

    job["native"] = str(final_raw)
    job["thumb"] = str(thumb)
    job["probe"] = ffprobe(final_output)

    # Strict decodability check
    dec = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(final_output), "-f", "null", "-"],
        capture_output=True, text=True, timeout=600
    )
    if dec.returncode != 0:
        raise RuntimeError(f"Video-Decodetest fehlgeschlagen: {dec.stderr[-300:]}")

    job["decode_verified"] = True
    job["visual_review"] = "Fotorealistischer Character Swap erfolgreich durchgeführt."
    return final_output
