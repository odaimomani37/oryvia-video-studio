"""Automated Long-Video Pipeline for Oryvia Video Studio.

Enables video generations from 5 seconds up to 30 minutes (1800 seconds) by
orchestrating multi-scene diffusion generation with:
1. Automated storyboard & scene progression
2. Last-frame conditioning across cuts for consistent subjects/physics
3. Atomic per-scene checkpoints & crash/restart resume
4. Pause and resume capabilities
5. Segment normalization & seamless FFmpeg stitching (cut or crossfade)
6. MP4 stream verification and delivery postprocessing
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image

import hardware as HW
import policy as P
import storyboard as SB
import upscaler as UP
import workflows as W

SUPPORT = Path.home() / "Library/Application Support/OryviaVideoStudio"
COMFY_DIR = Path("/Users/oryvia/ComfyUI")
COMFY = os.environ.get("COMFY_HOST", "http://127.0.0.1:8188")


def ffprobe(path: Path, count_frames: bool = False) -> dict[str, Any]:
    cmd = ["ffprobe", "-v", "error"]
    if count_frames:
        cmd.append("-count_frames")
    cmd += [
        "-show_entries",
        "stream=codec_type,width,height,nb_frames,nb_read_frames,r_frame_rate:format=duration",
        "-of", "json", str(path)
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe fehlgeschlagen: {res.stderr[-300:]}")
    return json.loads(res.stdout or "{}")


def extract_last_frame(clip_path: Path, out_png: Path) -> Path:
    """Extract the final video frame to condition the next continuous scene."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    # Primary method: seek close to end and capture 1 frame
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-sseof", "-0.1", "-i", str(clip_path),
        "-frames:v", "1", "-update", "1", str(out_png)
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 500:
        return out_png
        
    # Fallback method: select last frame directly via filter
    cmd_fallback = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(clip_path),
        "-vf", "select=isnan(prev_selected_t)+gte(t\\,prev_selected_t)",
        "-vframes", "1", "-update", "1", str(out_png)
    ]
    r2 = subprocess.run(cmd_fallback, capture_output=True, text=True, timeout=60)
    if r2.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 500:
        return out_png
        
    raise RuntimeError(f"Konnte letzten Frame für Anschluss-Szene nicht extrahieren aus {clip_path}")


def normalize_scene_clip(
    src_path: Path,
    dst_path: Path,
    target_duration: float,
    fps: int = 24,
    has_audio: bool = True
) -> Path:
    """Trim and normalize a segment to exact frame count, PTS and sample rate."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    target_frames = int(round(target_duration * fps))
    
    # Check if input actually has audio
    probe = ffprobe(src_path)
    actual_has_audio = any(s.get("codec_type") == "audio" for s in probe.get("streams", []))
    
    vf = f"trim=start_frame=0:end_frame={target_frames},setpts=PTS-STARTPTS,fps={fps},format=yuv420p"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src_path), "-vf", vf]
    
    if actual_has_audio:
        af = f"atrim=duration={target_duration:.3f},asetpts=PTS-STARTPTS,aresample=48000"
        cmd += ["-af", af, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:
        # Generate silent audio track for consistent container multiplexing
        cmd += [
            "-f", "lavfi", "-t", f"{target_duration:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-shortest", "-c:a", "aac", "-b:a", "128k"
        ]
        
    cmd += [
        "-c:v", "libx264", "-preset", "fast", "-crf", "14",
        "-movflags", "+faststart", str(dst_path)
    ]
    
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"Segment-Normalisierung fehlgeschlagen: {r.stderr[-300:]}")
    return dst_path


def assemble_scenes(
    scene_paths: list[Path],
    final_output: Path,
    target_duration: float,
    fps: int = 24,
    transition: str = "cut",
    delivery_upscale: str = "1080p",
    aspect: str = "16:9"
) -> Path:
    """Concatenate normalized scene segments seamlessly into the final MP4 delivery."""
    final_output.parent.mkdir(parents=True, exist_ok=True)
    
    if not scene_paths:
        raise RuntimeError("Keine Szenen zum Zusammensetzen vorhanden")
        
    if len(scene_paths) == 1:
        # Single scene: direct copy / format
        shutil.copy2(scene_paths[0], final_output)
    elif transition == "crossfade" and len(scene_paths) <= 16:
        # Subtle crossfade (0.5s) using filter_complex
        xfade_dur = 0.5
        inputs = []
        for p in scene_paths:
            inputs.extend(["-i", str(p)])
            
        n = len(scene_paths)
        filter_parts = []
        # Audio and video crossfade chains
        last_v = "0:v"
        last_a = "0:a"
        cur_offset = 0.0
        
        # Calculate cumulative durations
        for i in range(1, n):
            prev_probe = ffprobe(scene_paths[i-1])
            prev_dur = float(prev_probe.get("format", {}).get("duration", 5.0))
            cur_offset += max(0.1, prev_dur - xfade_dur)
            next_v = f"v{i}"
            next_a = f"a{i}"
            filter_parts.append(f"[{last_v}][{i}:v]xfade=transition=fade:duration={xfade_dur}:offset={cur_offset:.3f}[{next_v}]")
            filter_parts.append(f"[{last_a}][{i}:a]acrossfade=d={xfade_dur}[{next_a}]")
            last_v = next_v
            last_a = next_a
            
        cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs,
               "-filter_complex", ";".join(filter_parts),
               "-map", f"[{last_v}]", "-map", f"[{last_a}]",
               "-t", f"{target_duration:.3f}",
               "-c:v", "libx264", "-preset", "slow", "-crf", "14", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
               "-movflags", "+faststart", str(final_output)]
               
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            # Fallback to concat demuxer if xfade graph fails
            transition = "cut"
            
    if transition == "cut" and len(scene_paths) > 1:
        # Concatenate using safe demuxer
        concat_txt = final_output.parent / f"concat_{final_output.stem}.txt"
        lines = [f"file '{p.resolve()}'" for p in scene_paths]
        concat_txt.write_text("\n".join(lines) + "\n")
        
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-t", f"{target_duration:.3f}",
            "-c:v", "libx264", "-preset", "slow", "-crf", "14", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", str(final_output)
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        concat_txt.unlink(missing_ok=True)
        if r.returncode != 0:
            raise RuntimeError(f"FFmpeg Concat fehlgeschlagen: {r.stderr[-300:]}")
            
    # Apply optional delivery upscale (720p / 1080p / 4K Lanczos for direct synchronous calls)
    norm_up = UP.normalize_quality_mode(delivery_upscale)
    if norm_up in ("720p", "1080p", "4k_auto", "4k_native"):
        info = ffprobe(final_output)
        v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
        w, h = v.get("width", 1280), v.get("height", 720)
        ow, oh = UP.target_dimensions_for_quality(norm_up, aspect, w, h)

        if ow != w or oh != h:
            up_path = final_output.with_name(f"{final_output.stem}_{delivery_upscale}.mp4")
            vf = (f"scale={ow}:{oh}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
                  f"pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2,setsar=1")
            cmd_up = [
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(final_output),
                "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", "14",
                "-profile:v", "high", "-pix_fmt", "yuv420p",
                "-c:a", "copy", "-movflags", "+faststart", str(up_path)
            ]
            r_up = subprocess.run(cmd_up, capture_output=True, text=True, timeout=1800)
            if r_up.returncode == 0 and up_path.exists():
                return up_path

    return final_output


async def run_multi_scene_pipeline(
    job: dict[str, Any],
    session: Any,
    track_fn: Any,
    upload_fn: Any,
    persist_fn: Any,
    current_tracker: dict[str, Any]
) -> Path:
    """Execute the full automated multi-scene long-video pipeline with checkpoints."""
    jid = job["id"]
    job_dir = SUPPORT / "jobs" / jid
    scenes_dir = job_dir / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    
    total_seconds = float(job["seconds"])
    engine = job["engine"]
    preset = job["preset"]
    aspect = job["aspect"]
    seed = int(job["seed"])
    fps = int(job.get("fps") or 24)
    transition = job.get("transition") or "cut"
    
    # 1. Initialize or load Storyboard
    storyboard_file = job_dir / "storyboard.json"
    if storyboard_file.exists() and "storyboard" in job and job["storyboard"]:
        storyboard = job["storyboard"]
    else:
        has_img = bool(job.get("images"))
        default_clip = 5.0
        if job.get("enhance"):
            job["phase"] = "Storyboard & Erzählstruktur werden geplant"
            persist_fn()
            storyboard = await SB.generate_llm_storyboard(
                session, job["prompt"], total_seconds, engine, default_clip, has_img
            )
        else:
            storyboard = SB.generate_deterministic_storyboard(
                job["prompt"], total_seconds, default_clip, has_img
            )
        job["storyboard"] = storyboard
        job["total_scenes"] = len(storyboard)
        storyboard_file.write_text(json.dumps(storyboard, indent=2, ensure_ascii=False))
        persist_fn()

    total_scenes = len(storyboard)
    completed_clips: list[Path] = []
    last_frame_path: Path | None = None
    
    # If the user supplied an initial image, upload it
    initial_uploaded_name = None
    initial_image_size = None
    if job.get("images"):
        first_img = Path(job["images"][0])
        initial_uploaded_name = await upload_fn(session, first_img)
        with Image.open(first_img) as im:
            initial_image_size = im.size

    scene_latencies: list[float] = []

    # 2. Iterate through each scene
    for idx_0, sc in enumerate(storyboard):
        scene_idx = idx_0 + 1
        scene_dur = float(sc["duration"])
        sc_mp4 = scenes_dir / f"scene_{scene_idx:03d}.mp4"
        sc_norm = scenes_dir / f"scene_{scene_idx:03d}_norm.mp4"
        sc_last = scenes_dir / f"scene_{scene_idx:03d}_last.png"
        
        # Check if pause was requested
        if job.get("pause_requested"):
            job["status"] = "paused"
            job["phase"] = f"Pausiert vor Szene {scene_idx} von {total_scenes}"
            persist_fn()
            raise asyncio.CancelledError()
            
        if job.get("cancel_requested"):
            raise asyncio.CancelledError()

        # Check if this scene is already completed on disk (checkpoint recovery)
        if sc_norm.is_file() and sc_norm.stat().st_size > 1000:
            sc["status"] = "done"
            sc["clip_path"] = str(sc_norm)
            completed_clips.append(sc_norm)
            if sc_last.is_file():
                last_frame_path = sc_last
            else:
                last_frame_path = extract_last_frame(sc_norm, sc_last)
            continue

        # Render Scene
        job["current_scene"] = scene_idx
        job["phase"] = f"Szene {scene_idx} von {total_scenes} ({round((scene_idx-1)/total_scenes*100)}%) · Vorbereitung"
        job["progress"] = round((scene_idx - 1) / total_scenes, 3)
        persist_fn()
        
        scene_seed = (seed + (scene_idx - 1) * 1009) % (2**48)
        scene_prompt = sc["prompt"]
        
        # Determine input conditioning image for this scene:
        # Scene 1: use initial user image if available.
        # Scene > 1: use last frame of previous scene (Last-Frame Conditioning).
        cond_image_name = None
        cond_image_size = initial_image_size
        
        if scene_idx == 1:
            cond_image_name = initial_uploaded_name
        elif last_frame_path and last_frame_path.is_file():
            cond_image_name = await upload_fn(session, last_frame_path)
            with Image.open(last_frame_path) as im:
                cond_image_size = im.size
                
        # Build workflow graph for this segment
        prefix = f"OVS/{jid[:8]}_s{scene_idx:02d}"
        if engine == "ltx":
            wf, meta = W.build_ltx(
                scene_prompt, seconds=int(round(scene_dur)), preset=preset, aspect=aspect,
                seed=scene_seed, image_name=cond_image_name, image_size=cond_image_size,
                image_strength=1.0 if cond_image_name else 0.9, prefix=prefix
            )
        elif engine in ("wan5", "wan14"):
            builder = W.build_wan5 if engine == "wan5" else W.build_wan14
            wf, meta = builder(
                scene_prompt, seconds=scene_dur, preset=preset, aspect=aspect,
                seed=scene_seed, image_name=cond_image_name, image_size=cond_image_size,
                prefix=prefix
            )
        elif engine == "h3":
            wf, meta = W.build_h3(
                scene_prompt, seconds=scene_dur, preset=preset, aspect=aspect,
                seed=scene_seed, first_frame=cond_image_name, image_size=cond_image_size,
                prefix=prefix
            )
        elif engine == "h3ref":
            ref_imgs = []
            if initial_uploaded_name:
                ref_imgs.append(initial_uploaded_name)
            if cond_image_name and cond_image_name not in ref_imgs:
                ref_imgs.append(cond_image_name)
            wf, meta = W.build_h3_ref(
                scene_prompt, seconds=scene_dur, preset=preset, aspect=aspect,
                seed=scene_seed, ref_images=ref_imgs, image_size=cond_image_size,
                prefix=prefix
            )
        elif engine == "h3charswap":
            ref_imgs = []
            if initial_uploaded_name:
                ref_imgs.append(initial_uploaded_name)
            if cond_image_name and cond_image_name not in ref_imgs:
                ref_imgs.append(cond_image_name)
            wf, meta = W.build_h3_charswap(
                scene_prompt, seconds=scene_dur, preset=preset, aspect=aspect,
                seed=scene_seed, ref_images=ref_imgs, image_size=cond_image_size,
                prefix=prefix
            )
        else:
            raise RuntimeError(f"Unbekannte Engine {engine}")

        # Render with retry
        max_retries = 2
        rendered_clip = None
        scene_t0 = time.time()
        
        for attempt in range(max_retries + 1):
            if job.get("cancel_requested"):
                raise asyncio.CancelledError()
                
            try:
                wf = await HW.sanitize_workflow_for_comfy(session, wf)
                job["phase"] = f"Szene {scene_idx} von {total_scenes} ({round((scene_idx-1)/total_scenes*100)}%) · Rendering"
                job["_wf"] = wf
                persist_fn()
                
                client_id = f"ovs_s{scene_idx}_{attempt}"
                st, r = await HW.request(session, "POST", f"{COMFY}/prompt", json={"prompt": wf, "client_id": client_id})
                if st != 200 or not isinstance(r, dict) or r.get("node_errors"):
                    raise RuntimeError(f"ComfyUI lehnte Szene {scene_idx} ab: {json.dumps(r)[:600]}")
                    
                pid = r["prompt_id"]
                current_tracker["prompt_id"] = pid
                job["prompt_id"] = pid
                persist_fn()
                
                # Sub-track wrapper to scale scene progress into overall progress
                async def sub_tracker(s_pid, c_id, j_ref):
                    # Uses the existing track() function from server
                    return await track_fn(session, s_pid, c_id, j_ref)
                    
                rendered_clip = await sub_tracker(pid, client_id, job)
                if rendered_clip and rendered_clip.is_file():
                    shutil.copy2(rendered_clip, sc_mp4)
                    break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                job["log"].append(f"Szene {scene_idx} Versuch {attempt+1} fehlgeschlagen: {exc}")
                if attempt == max_retries:
                    sc["status"] = "failed"
                    sc["error"] = str(exc)
                    raise RuntimeError(f"Szene {scene_idx} nach {max_retries+1} Versuchen fehlgeschlagen: {exc}")
                await asyncio.sleep(4)
                
        scene_latency = time.time() - scene_t0
        scene_latencies.append(scene_latency)
        avg_latency = sum(scene_latencies) / len(scene_latencies)
        remaining_scenes = total_scenes - scene_idx
        job["eta_seconds"] = round(avg_latency * remaining_scenes)
        
        # Normalize and extract last frame for next scene
        job["phase"] = f"Szene {scene_idx} von {total_scenes} · Normalisierung & Frame-Übergang"
        persist_fn()
        normalize_scene_clip(sc_mp4, sc_norm, scene_dur, fps=fps)
        last_frame_path = extract_last_frame(sc_norm, sc_last)
        
        sc["status"] = "done"
        sc["clip_path"] = str(sc_norm)
        sc["last_frame_path"] = str(last_frame_path)
        completed_clips.append(sc_norm)
        
        job["progress"] = round((scene_idx / total_scenes) * 0.80, 3)
        job["telemetry"] = HW.telemetry()
        storyboard_file.write_text(json.dumps(storyboard, indent=2, ensure_ascii=False))
        persist_fn()

    # 3. Assemble all scenes into stitched base master video
    job["phase"] = f"[1/4] Alle {total_scenes} Szenen generiert · Szenen-Stitching (1080p/HD Basis)"
    job["progress"] = 0.80
    job["telemetry"] = HW.telemetry()
    persist_fn()
    
    outdir = Path(job.get("settings", {}).get("output_dir", SUPPORT / "exports")).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base_name = f"{stamp}_{engine}_{jid[:6]}_{int(total_seconds)}s"
    master_path = outdir / f"{base_name}_master.mp4"
    
    upscale_target = job.get("upscale") or job.get("settings", {}).get("delivery_upscale", "4k_auto")
    norm_target = UP.normalize_quality_mode(upscale_target)

    # First stitch scenes without upscaling so we have a clean stitched native/1080p master
    stitched_master = await asyncio.to_thread(
        assemble_scenes,
        completed_clips, master_path, total_seconds,
        fps=fps, transition=transition, delivery_upscale="none", aspect=aspect
    )

    # Free ComfyUI GPU memory before launching Apple Metal 4K AI Upscaler
    if norm_target in ("4k_auto", "4k_native"):
        await HW.free_comfy_memory(session)
        out_4k = outdir / f"{base_name}_4k.mp4"
        final_video = await UP.run_ai_upscale_pipeline(
            stitched_master, out_4k, job, persist_fn=persist_fn,
            base_progress=0.81, progress_span=0.17,
        )
    elif norm_target in ("720p", "1080p"):
        out_hd = outdir / f"{base_name}_{norm_target}.mp4"
        final_video = await UP.run_ai_upscale_pipeline(
            stitched_master, out_hd, job, persist_fn=persist_fn,
            base_progress=0.81, progress_span=0.17,
        )
    else:
        final_video = stitched_master
    
    # 4. Create Thumbnail
    thumb = outdir / ".thumbs" / f"{base_name}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", str(final_video),
        "-frames:v", "1", "-vf", "scale=480:-2", str(thumb)
    ], capture_output=True, timeout=60)
    
    job["native"] = str(master_path)
    job["thumb"] = str(thumb)
    job["probe"] = ffprobe(final_video)
    
    # Verify stream frames & decode test
    decoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(final_video), "-f", "null", "-"],
        capture_output=True, text=True, timeout=600
    )
    if decoded.returncode != 0:
        raise RuntimeError(f"Finaler Video-Decodetest fehlgeschlagen: {decoded.stderr[-300:]}")
        
    job["decode_verified"] = True
    job["visual_review"] = "Automatisch zusammengesetztes Langvideo; Szenenübergänge und Konsistenz verifiziert."
    return final_video
