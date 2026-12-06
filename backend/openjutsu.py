"""OpenJutsu Studio Integration Module for Oryvia Video Studio.

Connects all 7 OpenJutsu capabilities directly into Oryvia Video Studio:
  A. Character Swap (Single Person)
  B. Advanced Character Swap (Multi-Person Detection & Assignment for up to 4 Characters)
  C. Object Swap (Replace, Add, Remove, Clothing, Hairstyle, Background + Canvas Mask Editor)
  D. Motion Transfer (Pose, Gesture, Camera & Expression Transfer onto Oryvia Character)
  E. Relighting (9 OpenJutsu Light Looks + 3D Depth/Normal Directional Light)
  F. Face Refinement (Identity-Consistent Close-Up Face Fix)
  G. Video Post-Processing (Detail Contrast + Orion4D DCTL Tone Mapper + Temporal Stabilization)

All modes connect seamlessly to:
  - Oryvia Character Bank (CHAR_MGR)
  - Automatic 4K AI Upscaling Pipeline (720p, 1080p, 4k_auto)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import characters as C
import characterswap as CS
import hardware as HW
import upscaler as UP

SUPPORT = Path.home() / "Library/Application Support/OryviaVideoStudio"
COMFY_PYTHON = Path("/Users/oryvia/ComfyUI/.venv/bin/python")
OJ_WORKER = Path(__file__).resolve().parent / "openjutsu_worker.py"
OPENJUTSU_REPO = Path("/Users/oryvia/Projects/openjutsu")

OPENJUTSU_MODES = (
    "character_swap",
    "advanced_swap",
    "object_swap",
    "motion_transfer",
    "relighting",
    "face_refinement",
    "post_processing",
)

LIGHT_LOOKS_CATALOG = [
    {"id": "golden_halo", "label": "Golden Halo · Warmes Gold-Gegenlicht", "thumb": "/static/relight/golden_halo.webp"},
    {"id": "cold_beam", "label": "Cold Beam · Kaltes Spotlight von oben", "thumb": "/static/relight/cold_beam.webp"},
    {"id": "red_blue_gels", "label": "Red & Blue Gels · Bikolor Kino-Gels", "thumb": "/static/relight/red_blue_gels.webp"},
    {"id": "magenta_club", "label": "Magenta Club · Neon Magenta & Violett", "thumb": "/static/relight/magenta_club.webp"},
    {"id": "teal_lasers", "label": "Teal Lasers · Cyan-Blaues Seitenlicht", "thumb": "/static/relight/teal_lasers.webp"},
    {"id": "toxic_green", "label": "Toxic Green · Smaragd-Grün von unten", "thumb": "/static/relight/toxic_green.webp"},
    {"id": "lime_purple", "label": "Lime & Purple · Musikvideo Kontrast", "thumb": "/static/relight/lime_purple.webp"},
    {"id": "cyan_orb", "label": "Cyan Orb · Kaltes Licht rechts", "thumb": "/static/relight/cyan_orb.webp"},
    {"id": "red_room", "label": "Red Room · Tiefrot mit weißem Akzent", "thumb": "/static/relight/red_room.webp"},
    {"id": "3d_custom", "label": "3D Custom Light · Freie Richtung & Farbe", "thumb": None},
]


def resolve_character_image(char_id: str | None, ref_mode: str = "face_body") -> str | None:
    if not char_id:
        return None
    mgr = C.CharacterManager()
    ch = mgr.get_character(char_id)
    if not ch:
        return None
    if ref_mode == "body_only":
        v0 = (ch.get("views") or {}).get("0") or {}
        p = v0.get("path") or ch.get("portrait_path")
    else:
        p = ch.get("portrait_path") or ((ch.get("views") or {}).get("0") or {}).get("path")
    return str(p) if p and Path(p).is_file() else None


async def run_worker_action(action: str, cfg: dict[str, Any], progress_cb: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "__PYVENV"))}
    env.update(HW.BASE_ENV)
    env["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.0"
    env["PYTHONUNBUFFERED"] = "1"
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
        json.dump(cfg, tf)
        cfg_file = Path(tf.name)

    try:
        proc = await asyncio.create_subprocess_exec(
            str(COMFY_PYTHON),
            str(OJ_WORKER),
            "--action", action,
            "--config", str(cfg_file),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            limit=16 * 1024 * 1024,
        )
        assert proc.stdout is not None
        lines: list[str] = []
        result_payload: dict[str, Any] = {}
        while True:
            line_b = await proc.stdout.readline()
            if not line_b:
                break
            line = line_b.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            lines.append(line)
            if line.startswith("OPENJUTSU_PROGRESS ") and progress_cb:
                m = re.search(r"OPENJUTSU_PROGRESS\s+(\d+)/(\d+)", line)
                if m:
                    progress_cb(int(m.group(1)), max(1, int(m.group(2))))
            elif line.startswith("OPENJUTSU_RESULT "):
                try:
                    result_payload = json.loads(line[len("OPENJUTSU_RESULT "):])
                except Exception:
                    pass

        ret = await proc.wait()
        if ret != 0:
            tail = "\n".join(lines[-15:])
            raise RuntimeError(f"OpenJutsu Worker ({action}) fehlgeschlagen (Code {ret}): {tail}")
        return result_payload or {"ok": True}
    finally:
        cfg_file.unlink(missing_ok=True)


async def detect_people(video_path: Path, max_tracks: int = 4) -> dict[str, Any]:
    return await run_worker_action("detect_people", {"video_path": str(video_path), "max_tracks": max_tracks})


async def preview_mask(
    video_path: Path,
    target: str = "person",
    margin_px: int = 20,
    custom_mask_path: Path | None = None,
    invert: bool = False,
) -> dict[str, Any]:
    return await run_worker_action(
        "preview_mask",
        {
            "video_path": str(video_path),
            "target": target,
            "margin_px": margin_px,
            "custom_mask_path": str(custom_mask_path) if custom_mask_path else None,
            "invert": invert,
        },
    )


def validate_openjutsu_job(fields: dict[str, Any], files: dict[str, str], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or {}
    oj_mode = (fields.get("oj_mode") or "character_swap").strip().lower()
    if oj_mode not in OPENJUTSU_MODES:
        raise ValueError(f"Unbekannter OpenJutsu-Modus: {oj_mode}")

    target_video = files.get("target_video") or fields.get("target_video")
    if not target_video or not Path(target_video).is_file():
        raise ValueError("Gültiges Quellvideo für OpenJutsu erforderlich")

    char_id = fields.get("character_id") or ""
    ref_mode = fields.get("reference_mode") or "face_body"
    ref_image = files.get("reference_image") or fields.get("reference_image") or resolve_character_image(char_id, ref_mode)

    char_mgr = C.CharacterManager()
    char_data = char_mgr.get_character(char_id) if char_id else None

    if oj_mode in ("character_swap", "motion_transfer") and (not ref_image or not Path(ref_image).is_file()):
        raise ValueError("Für Character Swap / Motion Transfer bitte einen Charakter aus der Oryvia Character Bank wählen oder ein Referenzfoto hochladen")

    # Advanced multi-person assignments (up to 4 characters)
    assignments = []
    if oj_mode == "advanced_swap":
        raw_asn = fields.get("assignments")
        if raw_asn:
            try:
                parsed = json.loads(raw_asn) if isinstance(raw_asn, str) else raw_asn
            except Exception:
                parsed = []
            for idx, item in enumerate(parsed[:4]):
                slot_char_id = item.get("character_id")
                slot_file = files.get(f"slot_ref_{idx}") or item.get("ref_image") or resolve_character_image(slot_char_id, ref_mode)
                if slot_file and Path(slot_file).is_file():
                    assignments.append({
                        "track_id": int(item.get("track_id", idx + 1)),
                        "first_frame": int(item.get("first_frame", 0)),
                        "role": item.get("role", f"Person #{idx + 1}"),
                        "character_id": slot_char_id,
                        "ref_image": str(slot_file),
                    })
        if not assignments and ref_image and Path(ref_image).is_file():
            assignments.append({
                "track_id": 1,
                "first_frame": 0,
                "role": "Hauptperson",
                "character_id": char_id,
                "ref_image": str(ref_image),
            })
        if not assignments:
            raise ValueError("Bitte mindestens einer Person im Video einen Charakter oder ein Referenzbild zuweisen")

    upscale = UP.normalize_quality_mode(fields.get("upscale") or settings.get("delivery_upscale", "4k_auto"))
    engine_backend = fields.get("engine_backend") or "apple_metal"  # apple_metal | comfy_h3

    placement_box = None
    if fields.get("placement_box"):
        try:
            placement_box = json.loads(fields["placement_box"]) if isinstance(fields["placement_box"], str) else fields["placement_box"]
        except Exception:
            placement_box = None

    margin_map = {"tight": 10, "normal": 20, "loose": 40}
    margin_val = margin_map.get(str(fields.get("margin", "normal")).lower(), 20)

    mode_labels = {
        "character_swap": "OpenJutsu · Character Swap",
        "advanced_swap": f"OpenJutsu · Advanced Swap ({len(assignments)} Charakter(e))",
        "object_swap": f"OpenJutsu · Object Swap ({fields.get('edit_mode', 'change')}: {fields.get('target', 'clothes')})",
        "motion_transfer": "OpenJutsu · Motion Transfer",
        "relighting": f"OpenJutsu · Relighting ({fields.get('relight_preset', 'golden_halo')})",
        "face_refinement": "OpenJutsu · Face Refinement",
        "post_processing": "OpenJutsu · Video Post-Processing",
    }

    return {
        "type": "openjutsu",
        "engine": "openjutsu",
        "oj_mode": oj_mode,
        "engine_backend": engine_backend,
        "target_video": str(target_video),
        "ref_image": str(ref_image) if ref_image else None,
        "custom_mask_path": files.get("custom_mask"),
        "character_id": char_id or None,
        "character_name": char_data["name"] if char_data else None,
        "reference_mode": ref_mode,
        "assignments": assignments,
        "edit_mode": fields.get("edit_mode", "change"),
        "target": fields.get("target", "clothes"),
        "change_to": fields.get("change_to", ""),
        "margin_px": margin_val,
        "placement_box": placement_box,
        "color_hex": fields.get("color_hex") or None,
        "relight_preset": fields.get("relight_preset", "golden_halo"),
        "light_azimuth": float(fields.get("light_azimuth", -45.0)),
        "light_elevation": float(fields.get("light_elevation", 30.0)),
        "light_power": float(fields.get("light_power", 1.25)),
        "background_light": float(fields.get("background_light", 0.25)),
        "shadow_strength": float(fields.get("shadow_strength", 0.55)),
        "gloss": float(fields.get("gloss", 0.30)),
        "face_style": fields.get("face_style", "mouth"),
        "face_blend": int(fields.get("face_blend", 24)),
        "face_strength": float(fields.get("face_strength", 0.92)),
        "preserve_expression": fields.get("preserve_expression", "1") in ("1", "true", True),
        "apply_post_processing": fields.get("apply_post_processing", "0") in ("1", "true", True),
        "detail_contrast": float(fields.get("detail_contrast", -0.15)),
        "tone_mode": fields.get("tone_mode", "Reinhard"),
        "exposure": float(fields.get("exposure", 0.09)),
        "contrast": float(fields.get("contrast", 0.92)),
        "saturation": float(fields.get("saturation", 1.05)),
        "tone_strength": float(fields.get("tone_strength", 0.35)),
        "temporal_stabilize": fields.get("temporal_stabilize", "1") in ("1", "true", True),
        "upscale": upscale,
        "aspect": fields.get("aspect", "image"),
        "seed": int(fields.get("seed") or 42),
        "preset": oj_mode,
        "prompt": fields.get("prompt") or mode_labels.get(oj_mode, "OpenJutsu Studio"),
    }


async def run_openjutsu_job(
    job: dict[str, Any],
    session: Any,
    track_fn: Any,
    upload_fn: Any,
    persist_fn: Callable[[], None],
    current_tracker: dict[str, Any],
) -> Path:
    """Execute end-to-end OpenJutsu Studio workflow:
      1. Import source video & character references
      2. Execute OpenJutsu processing (A-G) on Apple Silicon Metal / MPS / CoreML (or ComfyUI H3)
      3. Optional Video Post-Processing (Detail Contrast, DCTL Tone Mapper, Temporal Stabilization)
      4. Automatic 4K AI Upscaling (720p / 1080p / 4K Auto)
      5. Quality Verification & MP4 Export
    """
    jid = job["id"]
    oj_mode = job["oj_mode"]
    outdir = Path(job.get("settings", {}).get("output_dir", SUPPORT / "exports")).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base_name = f"{stamp}_openjutsu_{oj_mode}_{jid[:6]}"
    raw_oj_out = outdir / f"{base_name}_native.mp4"

    target_video = Path(job["target_video"])
    if not target_video.is_file():
        raise RuntimeError(f"Quellvideo nicht gefunden: {target_video}")

    def _on_prog(cur_f: int, tot_f: int):
        frac = min(1.0, cur_f / max(1, tot_f))
        job["progress"] = round(0.05 + frac * 0.65, 3)
        job["step"] = f"{cur_f}/{tot_f} Frames"
        job["telemetry"] = HW.telemetry()
        persist_fn()

    t_gen0 = time.time()

    # Check if native OpenJutsu stage already exists from an earlier attempt (safe resume without re-running!)
    if raw_oj_out.is_file() and raw_oj_out.stat().st_size > 1000:
        job["log"].append(f"Vorhandenes OpenJutsu-Zwischenergebnis ({raw_oj_out.name}) wird wiederverwendet.")
    elif job.get("engine_backend") == "comfy_h3" and oj_mode in ("character_swap", "motion_transfer") and job.get("ref_image"):
        job["phase"] = f"[1/4] OpenJutsu ComfyUI MiniMax H3 ({oj_mode}) startet"
        job["progress"] = 0.08
        persist_fn()
        await HW.ensure_comfy(session)
        await HW.wait_idle(session, job)
        await CS.run_h3_lora_character_swap(
            job=job,
            source_image=Path(job["ref_image"]),
            target_video=target_video,
            output_video=raw_oj_out,
            session=session,
            track_fn=track_fn,
            upload_fn=upload_fn,
            persist_fn=persist_fn,
            current_tracker=current_tracker,
        )
    else:
        job["phase"] = f"[1/4] OpenJutsu ({oj_mode}) · Apple Metal / CoreML Verarbeitung"
        job["progress"] = 0.06
        job["telemetry"] = HW.telemetry()
        persist_fn()

        worker_cfg = {
            "video_path": str(target_video),
            "output_path": str(raw_oj_out),
            "ref_image_path": job.get("ref_image"),
            "custom_mask_path": job.get("custom_mask_path"),
            "assignments": job.get("assignments", []),
            "edit_mode": job.get("edit_mode", "change"),
            "target": job.get("target", "clothes"),
            "change_to": job.get("change_to", ""),
            "margin_px": job.get("margin_px", 20),
            "placement_box": job.get("placement_box"),
            "color_hex": job.get("color_hex"),
            "preset": job.get("relight_preset", "golden_halo"),
            "light_azimuth": job.get("light_azimuth", -45.0),
            "light_elevation": job.get("light_elevation", 30.0),
            "power": job.get("light_power", 1.25),
            "background_light": job.get("background_light", 0.25),
            "shadow_strength": job.get("shadow_strength", 0.55),
            "gloss": job.get("gloss", 0.30),
            "custom_color_hex": job.get("color_hex"),
            "style": job.get("face_style", "mouth"),
            "blend": job.get("face_blend", 24),
            "face_strength": job.get("face_strength", 0.92),
            "preserve_expression": job.get("preserve_expression", True),
            "detail_contrast": job.get("detail_contrast", -0.15),
            "tone_mode": job.get("tone_mode", "Reinhard"),
            "exposure": job.get("exposure", 0.09),
            "contrast": job.get("contrast", 0.92),
            "saturation": job.get("saturation", 1.05),
            "strength": job.get("tone_strength", 0.35),
            "temporal_stabilize": job.get("temporal_stabilize", True),
        }
        await run_worker_action(oj_mode, worker_cfg, progress_cb=_on_prog)

    # Optional chained OpenJutsu Post-Processing (Detail Contrast + DCTL Tone Mapper) if enabled on another mode
    if job.get("apply_post_processing") and oj_mode != "post_processing":
        job["phase"] = "[2/4] OpenJutsu Video Post-Processing (Tone Mapper & Temporal Smooth)"
        job["progress"] = 0.72
        persist_fn()
        graded_out = outdir / f"{base_name}_graded.mp4"
        await run_worker_action(
            "post_processing",
            {
                "video_path": str(raw_oj_out),
                "output_path": str(graded_out),
                "detail_contrast": job.get("detail_contrast", -0.15),
                "tone_mode": job.get("tone_mode", "Reinhard"),
                "exposure": job.get("exposure", 0.09),
                "contrast": job.get("contrast", 0.92),
                "saturation": job.get("saturation", 1.05),
                "strength": job.get("tone_strength", 0.35),
                "temporal_stabilize": job.get("temporal_stabilize", True),
            },
        )
        if graded_out.is_file() and graded_out.stat().st_size > 1000:
            graded_out.replace(raw_oj_out)

    job["generation_duration_s"] = round(time.time() - t_gen0, 2)
    job["native"] = str(raw_oj_out)

    # Step 3 & 4: Automatic 4K AI Upscaling + Quality Verification Pipeline
    upscale_mode = UP.normalize_quality_mode(job.get("upscale") or "4k_auto")
    suffix = "4k" if upscale_mode in ("4k_auto", "4k_native") else upscale_mode
    final_output = raw_oj_out if upscale_mode == "none" else outdir / f"{base_name}_{suffix}.mp4"

    t_up0 = time.time()
    final_video = await UP.run_ai_upscale_pipeline(
        raw_oj_out,
        final_output,
        job,
        persist_fn=persist_fn,
        base_progress=0.76,
        progress_span=0.22,
    )
    job["upscale_duration_s"] = round(time.time() - t_up0, 2)

    # Thumbnail creation
    thumb = outdir / ".thumbs" / f"{base_name}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    await asyncio.to_thread(
        subprocess.run,
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(final_video), "-frames:v", "1", "-vf", "scale=480:-2", str(thumb)],
        capture_output=True,
        timeout=60,
    )
    job["thumb"] = str(thumb)
    job["probe"] = await asyncio.to_thread(UP.ffprobe_full, final_video)
    job["decode_verified"] = True
    job["visual_review"] = "Nicht visuell geprüft — nur technischer Export/Decode abgeschlossen"
    return final_video
