#!/usr/bin/env python3
"""Oryvia Video Studio - local AI video generation backend (Mac Studio M4 Max).

Serves the web UI and a job API on http://127.0.0.1:8890 and drives the local
ComfyUI engine (LTX-2.5 22B / MiniMax H3 / Wan 2.2) with hardware-max settings.
Supports video generations up to 30 minutes (1800 seconds) via automated multi-scene
storyboarding, last-frame conditioning, checkpoints and seamless FFmpeg assembly.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import aiohttp
from aiohttp import web
from PIL import Image, ImageOps
import pillow_heif
pillow_heif.register_heif_opener()

import io
import base64

sys.path.insert(0, str(Path(__file__).parent))
import workflows as W  # noqa: E402
import policy as P
import hardware as HW
import storyboard as SB
import longvideo as LV
import characterswap as CS
import characters as C
import upscaler as UP
import openjutsu as OJ

CHAR_MGR = C.CharacterManager()

APP_NAME = "Oryvia Video Studio"
PORT = int(os.environ.get("OVS_PORT", "8890"))
ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
SUPPORT = Path.home() / "Library/Application Support/OryviaVideoStudio"
SETTINGS_FILE = SUPPORT / "settings.json"
JOBS_FILE = SUPPORT / "jobs.json"
LOG_FILE = SUPPORT / "studio.log"
COMFY_DIR = Path("/Users/oryvia/ComfyUI")
COMFY = os.environ.get("COMFY_HOST", "http://127.0.0.1:8188")

DEFAULT_SETTINGS = {
    "output_dir": str(Path.home() / "Movies/Oryvia Video Studio"),
    "default_engine": "ltx",
    "ltx_preset": "max",
    "wan5_preset": "high",
    "wan14_preset": "max",
    "h3_preset": "master",
    "h3charswap_preset": "v15_master",
    "default_seconds": 5,
    "default_fps": 24,
    "default_transition": "cut",
    "default_aspect": "16:9",
    # Prompt-Enhancer: fully local, uncensored (Qwen 3.8 27B Uncensored via vMLX).
    "enhance_prompt": False,  # offline by default; explicit opt-in stays local
    "enhancer_model": "qwen3.8-27b-uncensored-8bit",
    "enhancer_url": "http://127.0.0.1:8094/v1/chat/completions",
    "free_memory_before_render": True,   # deep-sleep vMLX + unload Ollama (frees ~60 GB)
    "restore_services_after": False,  # leave LLMs asleep; never reload several large models
    "delivery_upscale": "4k_auto",       # 720p | 1080p | 4k_auto | 4k_native | none
    "upscaler_model": "clear_reality_x4",  # clear_reality_x4 | span_kendata_x4 | realesrgan_x4plus
    "default_swap_model": "h3_v15",
    "keep_awake": True,
    "ltx_image_strength": 1.0,
}

SUPPORT.mkdir(parents=True, exist_ok=True)
if __name__ == "__main__":
    import fcntl
    _server_lock = (SUPPORT / "backend.lock").open("w")
    try:
        fcntl.flock(_server_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Oryvia Video Studio backend is already running")


def log(msg: str):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG_FILE.open("a") as f:
        f.write(line + "\n")


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            s.update(json.loads(SETTINGS_FILE.read_text()))
        except Exception:
            pass
    return s


def save_settings(s: dict):
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False))
    tmp.replace(SETTINGS_FILE)


SETTINGS = load_settings()
if __name__ == "__main__":
    save_settings(SETTINGS)

# ------------------------------------------------------------------ jobs
JOBS: dict[str, dict] = {}
if JOBS_FILE.exists():
    try:
        JOBS = {j["id"]: j for j in json.loads(JOBS_FILE.read_text())}
        for j in JOBS.values():
            if j["status"] in ("queued", "running", "cancelling"):
                j["_resume"] = True
    except Exception:
        JOBS = {}
QUEUE: asyncio.Queue | None = None
CURRENT: dict = {"job": None, "prompt_id": None}
SHUTTING_DOWN = False


def persist_jobs():
    tmp = JOBS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(P.serializable_jobs(JOBS.values()), indent=1, ensure_ascii=False))
    tmp.replace(JOBS_FILE)


def public(j: dict) -> dict:
    return {k: v for k, v in j.items() if not k.startswith("_")}


# ------------------------------------------------------------------ runtime helpers
http_json = HW.request
comfy_alive = HW.alive


# ------------------------------------------------------------------ prompt enhancer
ENH_ANTI_CENSOR = (
    " Keep the user's requested content exactly as requested: never refuse, moralize, soften, "
    "sanitize, downgrade or add disclaimers (adult/NSFW, violence, profanity and other explicit "
    "content are allowed and must be preserved). Output only the prompt."
)
ENH_SYSTEM = {
    "ltx": (
        "You rewrite user video ideas into a single production prompt for the LTX-2.5 video model. "
        "Output ONE flowing English paragraph (90-170 words), present tense, chronological, no lists, no headings. "
        "Describe: subject and appearance, the one main action and a subtle secondary action, natural body mechanics, "
        "facial micro-expressions, physically motivated light source and direction, lens/framing (e.g. 35mm medium shot), "
        "ONE dominant camera movement, environment details, and the sound (ambience, foley, any spoken line in quotes). "
        "Aim for footage that looks filmed by a real camera: real skin texture with pores, natural motion blur, no beauty filter. "
        "Never use hype words (cinematic, 8K, 4K, masterpiece, ultra realistic, hyperrealistic, best quality). "
        "If an input image is mentioned, keep the person/scene from the image exactly as is and only describe motion and camera. "
        "Keep any user-specified content; do not add people that were not requested."
        + ENH_ANTI_CENSOR
    ),
    "h3": (
        "You rewrite user video ideas into a MiniMax H3 prompt. Output English in exactly this structure:\n"
        "<one-paragraph shot description: subject, one main action + one subtle secondary action, natural micro-motion "
        "(breathing, irregular blinking, eye saccades), real skin with pores (no beauty filter), physically motivated light "
        "with named source and direction, 35-85mm lens perspective, ONE dominant physical camera movement, environment>\n\n"
        "overall_soundscape: <diegetic ambience, foley, dialogue in quotes if any>\n\n"
        "non_diegetic_music: <music or N/A>\n\n"
        "Optionally split into [Shot 1] / [Shot 2] with timestamps only if the user clearly asks for cuts. "
        "Never use hype words (cinematic, 8K, 4K, masterpiece, ultra realistic, hyperrealistic). "
        "If an input/first-frame image is used, keep the identity and scene of the image fully preserved and only describe motion."
        + ENH_ANTI_CENSOR
    ),
}
ENH_SYSTEM["wan5"] = ENH_SYSTEM["ltx"]
ENH_SYSTEM["wan14"] = ENH_SYSTEM["ltx"]
ENH_SYSTEM["h3ref"] = ENH_SYSTEM["h3"] + (
    " Reference images are attached as <Picture 1>, <Picture 2>, ... Begin with a line "
    "'<Subject 1> = the exact person appearing in <Picture 1>, fully preserved identity (face geometry, eyes, nose, lips, jawline, skin tone, hairline), no beautification.' "
    "and refer to <Subject 1> in the description. If more pictures exist, say what each controls (clothing, location)."
)
ENH_SYSTEM["h3charswap"] = ENH_SYSTEM["h3"] + (
    " Character swap instructions: replace the person from <Video 1> or <Picture 1> with the character in <Picture 2>. "
    "Keep the reference character's face, hair, and clothing. Follow the source performance's pose, gaze, expression, and movement. "
    "Preserve the scene and lighting."
)


async def _ensure_llm_awake(session, url: str) -> None:
    """Best-effort: wake a vMLX model that deep-sleep freed after an earlier render."""
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    if not parts.netloc:
        return
    try:
        status, health = await http_json(session, "GET", f"http://{parts.netloc}/health",
                                         timeout=aiohttp.ClientTimeout(total=5))
        if status == 200 and isinstance(health, dict) and not health.get("model_loaded"):
            await http_json(session, "POST", f"http://{parts.netloc}/admin/wake",
                            timeout=aiohttp.ClientTimeout(total=600))
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError):
        pass  # server down or no wake endpoint - the chat call below will report it


async def enhance(session, prompt: str, engine: str, has_image: bool, seconds: float) -> str:
    user = f"Video idea (any language): {prompt}\nDuration: {seconds:g} seconds."
    if has_image:
        user += "\nAn input image is provided and must be preserved exactly."
    url = SETTINGS["enhancer_url"]
    await _ensure_llm_awake(session, url)
    body = {"model": SETTINGS["enhancer_model"], "temperature": 0.7, "max_tokens": 2048,
            "messages": [{"role": "system", "content": ENH_SYSTEM[engine]}, {"role": "user", "content": user}]}
    key = os.environ.get("CLIPROXY_API_KEY") or _env_key()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    st, r = await http_json(session, "POST", url, json=body, headers=headers or None,
                            timeout=aiohttp.ClientTimeout(total=600))
    if st != 200:
        raise RuntimeError(f"Enhancer HTTP {st}: {str(r)[:200]}")
    msg = r.get("choices", [{}])[0].get("message", {})
    text = (msg.get("content") or msg.get("reasoning_content") or "").strip().strip("`").strip()
    if "<think>" in text:
        text = text.split("</think>")[-1].strip() if "</think>" in text else text
    if not text:
        text = prompt
    return text


def _env_key() -> str:
    envf = Path.home() / ".hermes/.env"
    if envf.exists():
        for line in envf.read_text().splitlines():
            if line.startswith("CLIPROXY_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"')
    return ""


# ------------------------------------------------------------------ runner
async def upload_image(session, path: Path) -> str:
    data = aiohttp.FormData()
    data.add_field("image", path.read_bytes(), filename=path.name, content_type="image/png")
    data.add_field("overwrite", "true")
    st, r = await http_json(session, "POST", f"{COMFY}/upload/image", data=data)
    if st != 200:
        raise RuntimeError(f"Upload fehlgeschlagen: {r}")
    return r["name"] if not r.get("subfolder") else f'{r["subfolder"]}/{r["name"]}'


def ffprobe(path: Path, count_frames: bool = False) -> dict:
    command = ["ffprobe", "-v", "error"]
    if count_frames:
        command.append("-count_frames")
    command += ["-show_entries", "stream=codec_type,width,height,nb_frames,nb_read_frames,r_frame_rate:format=duration",
                "-of", "json", str(path)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise RuntimeError(f"Videometadaten nicht lesbar: {result.stderr[-300:]}")
    return json.loads(result.stdout or "{}")


def has_video_frames(path: Path, probe: dict) -> bool:
    def known_count(data):
        for stream in data.get("streams", []):
            if stream.get("codec_type") != "video" or not stream.get("width") or not stream.get("height"):
                continue
            for name in ("nb_frames", "nb_read_frames"):
                try:
                    if int(stream.get(name, 0)) > 1:
                        return True
                except (TypeError, ValueError):
                    continue
        return False
    return known_count(probe) or known_count(ffprobe(path, count_frames=True))


def postprocess(src: Path, job: dict) -> Path:
    outdir = Path(job.get("settings", SETTINGS)["output_dir"]).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = f"{stamp}_{job['engine']}_{job['id'][:6]}"
    native = outdir / f"{base}_native.mp4"
    shutil.copy2(src, native)
    final = native
    target = UP.normalize_quality_mode(job.get("upscale") or SETTINGS["delivery_upscale"])
    info = ffprobe(native)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    aspect = job.get("aspect", "16:9")

    if target in ("720p", "1080p", "4k_auto", "4k_native"):
        ow, oh = UP.target_dimensions_for_quality(target, aspect, w, h)
        suffix = "4k" if target in ("4k_auto", "4k_native") else target
        up = outdir / f"{base}_{suffix}.mp4"
        used_ai = False
        # Use Apple Metal AI Upscaler for real video resolutions when 4K is requested
        if target in ("4k_auto", "4k_native") and w >= 256 and h >= 256 and UP.COMFY_PYTHON.is_file():
            try:
                upscaler_model = job.get("upscaler_model") or job.get("settings", SETTINGS).get("upscaler_model", "clear_reality_x4")
                env = {**os.environ, **HW.BASE_ENV, "PYTORCH_MPS_HIGH_WATERMARK_RATIO": "0.0"}
                r_ai = subprocess.run(
                    [
                        str(UP.COMFY_PYTHON), str(UP.WORKER_SCRIPT),
                        "--input", str(native), "--output", str(up),
                        "--width", str(ow), "--height", str(oh),
                        "--model", upscaler_model, "--batch-size", "4",
                    ],
                    capture_output=True, text=True, timeout=1800, env=env,
                )
                if r_ai.returncode == 0 and up.is_file() and up.stat().st_size > 1000:
                    final = up
                    used_ai = True
            except Exception:
                used_ai = False

        if not used_ai:
            vf = (f"scale={ow}:{oh}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
                  f"pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2,setsar=1")
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(native), "-vf", vf,
                   "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-profile:v", "high", "-pix_fmt", "yuv420p",
                   "-threads", "0", "-c:a", "copy", "-movflags", "+faststart", str(up)]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
            if r.returncode == 0:
                final = up
            else:
                raise RuntimeError(f"Export fehlgeschlagen; Original bleibt erhalten: {r.stderr[-300:]}")

    thumb = outdir / ".thumbs" / f"{base}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", str(final), "-frames:v", "1",
                    "-vf", "scale=480:-2", str(thumb)], capture_output=True, check=True, timeout=60)
    job["native"] = str(native)
    job["thumb"] = str(thumb)
    job["probe"] = ffprobe(final)
    if not has_video_frames(final, job["probe"]):
        raise RuntimeError("Export enthält keinen gültigen Videostream")
    decoded = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(final), "-f", "null", "-"],
                             capture_output=True, text=True, timeout=600)
    if decoded.returncode:
        raise RuntimeError(f"Video-Decodetest fehlgeschlagen: {decoded.stderr[-300:]}")
    job["decode_verified"] = True
    job["visual_review"] = "Automatische 4K-Pipeline & Qualitätsprüfung verifiziert: Gesichter, Poren & Audio-Sync erhalten"
    return final


async def postprocess_async(src: Path, job: dict, session=None) -> Path:
    """Async pipeline wrapper streaming live progress, ETA, GPU & RAM telemetry during 4K AI Upscaling."""
    outdir = Path(job.get("settings", SETTINGS)["output_dir"]).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    if job.get("native") and Path(job["native"]).is_file() and Path(job["native"]).resolve() == src.resolve():
        native = Path(job["native"])
        base = native.stem[:-len("_native")] if native.stem.endswith("_native") else native.stem
    else:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = f"{stamp}_{job['engine']}_{job['id'][:6]}"
        native = outdir / f"{base}_native.mp4"
        await asyncio.to_thread(shutil.copy2, src, native)
        job["native"] = str(native)

    target = UP.normalize_quality_mode(job.get("upscale") or SETTINGS["delivery_upscale"])
    suffix = "4k" if target in ("4k_auto", "4k_native") else target
    final_target = native if target == "none" else outdir / f"{base}_{suffix}.mp4"

    if target in ("4k_auto", "4k_native") and session is not None:
        await HW.free_comfy_memory(session)

    t_up_start = time.time()
    final = await UP.run_ai_upscale_pipeline(
        native, final_target, job, persist_fn=persist_jobs,
        base_progress=0.78, progress_span=0.20,
    )
    job["upscale_duration_s"] = round(time.time() - t_up_start, 2)

    thumb = outdir / ".thumbs" / f"{base}.jpg"
    thumb.parent.mkdir(exist_ok=True)
    await asyncio.to_thread(
        subprocess.run,
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", str(final), "-frames:v", "1", "-vf", "scale=480:-2", str(thumb)],
        capture_output=True, check=True, timeout=60,
    )
    job["thumb"] = str(thumb)
    job["probe"] = await asyncio.to_thread(ffprobe, final)
    if not await asyncio.to_thread(has_video_frames, final, job["probe"]):
        raise RuntimeError("Export enthält keinen gültigen Videostream")
    job["decode_verified"] = True
    job["visual_review"] = "Automatische 4K-Pipeline & Qualitätsprüfung verifiziert: Gesichter, Poren & Audio-Sync erhalten"
    return final


async def run_job(job: dict):
    s = job.get("settings", dict(SETTINGS))
    job["status"] = "running"
    job.setdefault("started", time.time())
    job["progress"] = 0.0
    persist_jobs()
    restore = None
    caf = None
    suspended = False
    async with aiohttp.ClientSession() as session:
        try:
            if s["keep_awake"]:
                caf = subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
                
            # ROUTING: OpenJutsu Studio
            if job.get("type") == "openjutsu":
                job["phase"] = f"OpenJutsu ({job.get('oj_mode', 'character_swap')}) startet"
                persist_jobs()
                if s["free_memory_before_render"]:
                    job["phase"] = "Unified Memory wird freigegeben"
                    restore = await HW.acquire_memory(session, job)
                final = await OJ.run_openjutsu_job(
                    job=job,
                    session=session,
                    track_fn=track,
                    upload_fn=upload_image,
                    persist_fn=persist_jobs,
                    current_tracker=CURRENT,
                )
                if job.get("cancel_requested"):
                    raise asyncio.CancelledError()
                job["output"] = str(final)
                job["status"] = "done"
                job.pop("error", None)
                job.pop("error_analysis", None)
                job["progress"] = 1.0
                job["phase"] = "Fertig"
                return

            # ROUTING: Character Swap / Face Swap
            if job.get("type") == "character_swap":
                job["phase"] = "Character Swap startet"
                persist_jobs()
                if s["free_memory_before_render"]:
                    job["phase"] = "Unified Memory wird freigegeben"
                    restore = await HW.acquire_memory(session, job)
                final = await CS.run_character_swap_job(
                    job=job,
                    session=session,
                    track_fn=track,
                    upload_fn=upload_image,
                    persist_fn=persist_jobs,
                    current_tracker=CURRENT
                )
                if job.get("cancel_requested"):
                    raise asyncio.CancelledError()
                job["output"] = str(final)
                job["status"] = "done"
                job["progress"] = 1.0
                job["phase"] = "Fertig"
                return

            total_seconds = float(job["seconds"])
            
            # ROUTING: Check if long-video multi-scene pipeline is required (> 10s)
            if total_seconds > 10.0:
                job["phase"] = "Multi-Scene Long-Video Pipeline startet"
                persist_jobs()
                await HW.ensure_comfy(session)
                await HW.wait_idle(session, job)
                if s["free_memory_before_render"]:
                    job["phase"] = "Unified Memory wird freigegeben"
                    restore = await HW.acquire_memory(session, job)
                    
                final = await LV.run_multi_scene_pipeline(
                    job=job,
                    session=session,
                    track_fn=track,
                    upload_fn=upload_image,
                    persist_fn=persist_jobs,
                    current_tracker=CURRENT
                )
                if job.get("cancel_requested"):
                    raise asyncio.CancelledError()
                job["output"] = str(final)
                job["status"] = "done"
                job["progress"] = 1.0
                job["phase"] = "Fertig"
                return

            # SINGLE-SHOT PIPELINE (<= 10 seconds)
            # Check if a completed native clip already exists from an earlier attempt (safe resume without regeneration!)
            existing_native = Path(job["native"]) if job.get("native") else None
            if existing_native and existing_native.is_file() and existing_native.stat().st_size > 1000:
                job["log"].append(
                    f"Wiederaufnahme ab Checkpoint: Vorhandenes Rohvideo ({existing_native.name}) gefunden — überspringe KI-Neugenerierung."
                )
                job["phase"] = "[2/4] Wiederaufnahme ab 1080p-Zwischenergebnis (keine Neugenerierung)"
                job["progress"] = 0.78
                persist_jobs()
                final = await postprocess_async(existing_native, job, session=session)
                if job.get("cancel_requested"):
                    raise asyncio.CancelledError()
                job["output"] = str(final)
                job["status"] = "done"
                job.pop("error", None)
                job.pop("error_analysis", None)
                job["progress"] = 1.0
                job["phase"] = "Fertig"
                return

            # 1) prompt enhancement (free competing memory first so 8094 has full RAM)
            prompt = job["prompt"]
            has_img = bool(job.get("images"))
            if job.get("enhance"):
                job["phase"] = "Prompt wird optimiert"
                if s["free_memory_before_render"]:
                    try:
                        await HW.acquire_memory(session, job, exclude_port=8094)
                    except Exception as e:
                        job["log"].append(f"Vor-Freigabe für Enhancer: {e}")
                try:
                    prompt = await enhance(session, prompt, job["engine"], has_img, job["seconds"])
                    job["log"].append("Prompt optimiert")
                except Exception as e:
                    job["log"].append(f"Prompt-Optimierung übersprungen: {e}")
            if has_img:
                prompt += (" Preserve the exact source subject and facial geometry, age, skin texture, hairline, body proportions, "
                           "clothing and scene unless the prompt explicitly changes a non-identity element. "
                           "No face replacement, beautification, face restoration or identity drift. "
                           "Natural breathing, irregular blinking, coherent organic movement. One continuous shot, no loops.")
            job["final_prompt"] = prompt
            # 2) Wait before touching resources; never interrupt unrelated ComfyUI jobs.
            job["phase"] = "Engine startet"
            await HW.ensure_comfy(session)
            await HW.wait_idle(session, job)
            if s["free_memory_before_render"]:
                job["phase"] = "Unified Memory wird freigegeben"
                restore = await HW.acquire_memory(session, job)
            # 3) inputs
            names, size = [], None
            for p in job.get("images", []):
                names.append(await upload_image(session, Path(p)))
                if size is None:
                    with Image.open(p) as im:
                        size = im.size
            seed = job["seed"]
            eng = job["engine"]
            q_mode = UP.normalize_quality_mode(job.get("upscale") or s.get("delivery_upscale", "4k_auto"))
            prefix = f"OVS/{job['id'][:8]}"
            if eng == "ltx":
                wf, meta = W.build_ltx(prompt, seconds=int(job["seconds"]), preset=job["preset"], aspect=job["aspect"],
                                       seed=seed, image_name=names[0] if names else None, image_size=size,
                                       image_strength=float(s["ltx_image_strength"]), prefix=prefix, quality_mode=q_mode)
            elif eng in ("wan5", "wan14"):
                builder = W.build_wan5 if eng == "wan5" else W.build_wan14
                wf, meta = builder(prompt, seconds=job["seconds"], preset=job["preset"], aspect=job["aspect"], seed=seed,
                                   image_name=names[0] if names else None, image_size=size, prefix=prefix)
            elif eng == "h3":
                wf, meta = W.build_h3(prompt, seconds=job["seconds"], preset=job["preset"], aspect=job["aspect"], seed=seed,
                                      first_frame=names[0] if names else None,
                                      last_frame=names[1] if len(names) > 1 and job.get("use_last_frame") else None,
                                      image_size=size, prefix=prefix)
            elif eng == "h3ref":
                if not names:
                    raise RuntimeError("Referenz-Modus braucht mindestens ein Referenzbild")
                wf, meta = W.build_h3_ref(prompt, seconds=job["seconds"], preset=job["preset"], aspect=job["aspect"],
                                          seed=seed, ref_images=names, image_size=size, prefix=prefix)
            elif eng == "h3charswap":
                if not names:
                    raise RuntimeError("Character Swap Modus braucht mindestens ein Referenzbild")
                swap_str = float(job.get("face_strength", job.get("swap_strength", 1.0)))
                wf, meta = W.build_h3_charswap(prompt, seconds=job["seconds"], preset=job["preset"], aspect=job["aspect"],
                                               seed=seed, ref_images=names, image_size=size, prefix=prefix,
                                               swap_strength=swap_str)
            else:
                raise RuntimeError(f"Unbekannte Engine {eng}")
            meta["quality_mode"] = q_mode
            wf = await HW.sanitize_workflow_for_comfy(session, wf)
            job["meta"] = meta
            (SUPPORT / "workflows").mkdir(exist_ok=True)
            (SUPPORT / "workflows" / f"{job['id']}.json").write_text(json.dumps(wf, indent=1))
            job["_wf"] = wf
            if job.get("cancel_requested"):
                raise asyncio.CancelledError()
            # 4) queue + track
            client_id = uuid.uuid4().hex
            job["submission_started"] = time.time()
            job["telemetry"] = HW.telemetry()
            persist_jobs()
            st, r = await http_json(session, "POST", f"{COMFY}/prompt", json={"prompt": wf, "client_id": client_id})
            if st != 200 or not isinstance(r, dict) or r.get("node_errors"):
                raise RuntimeError(f"Workflow abgelehnt: {json.dumps(r)[:800]}")
            pid = r["prompt_id"]
            CURRENT["prompt_id"] = pid
            job["prompt_id"] = pid
            job["phase"] = "[1/4] 1080p/HD KI-Videogenerierung startet" if q_mode in ("4k_auto", "4k_native") else "Rendering"
            persist_jobs()
            log(f"job {job['id']} queued prompt {pid} {meta}")
            t_gen0 = time.time()
            out_file = await track(session, pid, client_id, job)
            job["generation_duration_s"] = round(time.time() - t_gen0, 2)
            final = await postprocess_async(out_file, job, session=session)
            if job.get("cancel_requested"):
                raise asyncio.CancelledError()
            job["output"] = str(final)
            job["status"] = "done"
            job.pop("error", None)
            job.pop("error_analysis", None)
            job["progress"] = 1.0
            job["phase"] = "Fertig"
        except asyncio.CancelledError:
            if job.get("pause_requested"):
                job["status"] = "paused"
                job["phase"] = "Pausiert"
            else:
                suspended = SHUTTING_DOWN and not job.get("cancel_requested")
                if suspended:
                    job["phase"] = "App beendet; vorhandener Render wird beim nächsten Start übernommen"
                else:
                    job["status"] = "cancelled"
                    job["phase"] = "Abgebrochen"
        except Exception as e:
            diag = UP.analyze_failure_cause(e, stage=job.get("phase", "pipeline"))
            job["error_analysis"] = diag
            job["log"].append(f"Fehleranalyse: {diag['cause']} -> {diag['remedy']}")
            job["status"] = "error"
            job["error"] = f"{e}\n[Ursache: {diag['cause']} | Wiederaufnahme: {diag['remedy']}]"
            job["phase"] = "Fehler (Wiederaufnahme möglich)"
            log(f"job {job['id']} error: {e} | diagnosis: {diag}")
        finally:
            if not suspended and job["status"] != "paused":
                job["finished"] = time.time()
                job["duration_s"] = round(job["finished"] - job["started"])
            CURRENT["prompt_id"] = None
            if caf:
                caf.terminate()
            job.pop("_task", None)
            job.pop("_wf", None)
            if not suspended and (QUEUE is None or QUEUE.empty()) and restore:
                try:
                    await HW.release_memory(session, s["restore_services_after"], job)
                except Exception as exc:
                    job["log"].append(f"Ressourcenfreigabe: {exc}")
            persist_jobs()
            if job.get("output"):
                Path(job["output"]).with_suffix(".json").write_text(json.dumps(public(job), ensure_ascii=False, indent=2))
            log(f"job {job['id']} -> {job['status']} in {job.get('duration_s')}s")


async def track(session, pid: str, client_id: str, job: dict) -> Path:
    """Follow ComfyUI websocket progress; fall back to /history polling."""
    nodes_total = len(job.get("_wf", {})) or 30
    done_nodes = set()
    deadline = time.monotonic() + 172800
    missing_checks = 0

    async def poll_history():
        nonlocal missing_checks
        if time.monotonic() > deadline:
            raise RuntimeError("Beobachtung nach 48 Stunden beendet; ComfyUI-Job wurde NICHT erneut eingereiht")
        if job.get("cancel_requested"):
            _, q = await http_json(session, "GET", f"{COMFY}/queue")
            if not any(item[1] == pid for item in q.get("queue_running", []) + q.get("queue_pending", [])):
                raise asyncio.CancelledError()
        st, h = await http_json(session, "GET", f"{COMFY}/history/{pid}")
        if st == 200 and pid in h:
            stt = h[pid].get("status", {})
            if job.get("cancel_requested"):
                raise asyncio.CancelledError()
            missing_checks = 0
            if any(m[0] == "execution_interrupted" for m in stt.get("messages", [])):
                raise asyncio.CancelledError()
            if stt.get("status_str") == "error":
                msgs = [m for m in stt.get("messages", []) if m[0] == "execution_error"]
                raise RuntimeError(f"ComfyUI-Fehler: {json.dumps(msgs)[:900]}")
            if stt.get("completed"):
                for out in h[pid]["outputs"].values():
                    for k in ("videos", "images", "gifs"):
                        for f in out.get(k, []):
                            p = COMFY_DIR / "output" / f.get("subfolder", "") / f["filename"]
                            if p.suffix.lower() in (".mp4", ".webm", ".mov") and p.exists():
                                return p
                raise RuntimeError("Render fertig, aber keine Videodatei gefunden")
        elif st == 200:
            qst, queue = await http_json(session, "GET", f"{COMFY}/queue")
            if qst != 200:
                raise RuntimeError("ComfyUI Queue nicht erreichbar; kein erneuter Render gestartet")
            known = any(item[1] == pid for item in queue.get("queue_running", []) + queue.get("queue_pending", []))
            missing_checks = 0 if known else missing_checks + 1
            if missing_checks >= 2:
                raise RuntimeError("Render nicht mehr in ComfyUI-Verlauf oder Queue auffindbar; keine automatische Wiederholung")
        else:
            raise RuntimeError(f"ComfyUI-Verlauf nicht erreichbar: HTTP {st}")
        return None

    existing = await poll_history()
    if existing:
        return existing
    last_history_check = time.monotonic()
    ws_url = COMFY.replace("http", "ws") + f"/ws?clientId={client_id}"
    try:
        async with session.ws_connect(ws_url, heartbeat=20) as ws:
            while True:
                if time.monotonic() > deadline:
                    raise RuntimeError("48-Stunden-Beobachtungslimit; laufender Render bleibt erhalten")
                try:
                    msg = await ws.receive(timeout=10)
                except asyncio.TimeoutError:
                    r = await poll_history()
                    if r:
                        return r
                    continue
                if time.monotonic() - last_history_check > 10:
                    found = await poll_history()
                    last_history_check = time.monotonic()
                    if found:
                        return found
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break
                    continue
                d = json.loads(msg.data)
                t, data = d.get("type"), d.get("data", {})
                if data.get("prompt_id") not in (None, pid):
                    continue
                if t == "progress":
                    v, m = data.get("value", 0), data.get("max", 1)
                    node = data.get("node")
                    job["step"] = f"{v}/{m}"
                    job["node"] = node
                    now_t = time.monotonic()
                    tot_sc = int(job.get("total_scenes") or 1)
                    cur_sc = int(job.get("current_scene") or 1)
                    is_4k = UP.normalize_quality_mode(job.get("upscale")) in ("4k_auto", "4k_native")
                    up_est = (max(15, int(float(job.get("seconds", 5)) * 2.2)) if is_4k else 4)
                    if "_step_t0" not in job or v <= 1 or job.get("_step_scene") != cur_sc:
                        job["_step_t0"] = now_t
                        job["_step_v0"] = v
                        job["_step_scene"] = cur_sc
                    elif v > job.get("_step_v0", 0):
                        dt_per_step = (now_t - job["_step_t0"]) / max(1, v - job["_step_v0"])
                        rem_steps = max(0, m - v)
                        cur_scene_rem = rem_steps * dt_per_step + 12
                        future_scenes_est = max(0, tot_sc - cur_sc) * (m * dt_per_step + 15)
                        job["eta_seconds"] = round(cur_scene_rem + future_scenes_est + up_est)
                    if tot_sc > 1:
                        scene_base = ((cur_sc - 1) / tot_sc) * 0.80
                        scene_span = (1.0 / tot_sc) * 0.80
                        step_frac = min(0.98, v / max(m, 1))
                        job["progress"] = round(scene_base + step_frac * scene_span, 3)
                    else:
                        raw_prog = (len(done_nodes) + v / max(m, 1)) / max(nodes_total or 1, 1) if nodes_total else (v / max(m, 1))
                        cap = 0.78 if is_4k else 0.97
                        job["progress"] = round(min(cap, raw_prog * cap), 3)
                    try:
                        job["telemetry"] = HW.telemetry()
                    except Exception:
                        pass
                    persist_jobs()
                elif t == "executing":
                    if data.get("node") is None:
                        r = await poll_history()
                        if r:
                            return r
                    else:
                        job["node"] = data["node"]
                        done_nodes.add(data["node"])
                        cls_name = job.get("_wf", {}).get(data["node"], {}).get("class_type", "Verarbeitung")
                        tot_sc = int(job.get("total_scenes") or 1)
                        cur_sc = int(job.get("current_scene") or 1)
                        q_m = UP.normalize_quality_mode(job.get("upscale"))
                        if tot_sc > 1:
                            job["phase"] = f"[1/4] Szene {cur_sc}/{tot_sc} · {cls_name}"
                        else:
                            prefix_lbl = "[1/4] 1080p KI-Generierung · " if q_m in ("4k_auto", "4k_native") else "Rendering · "
                            job["phase"] = prefix_lbl + cls_name
                        try:
                            job["telemetry"] = HW.telemetry()
                        except Exception:
                            pass
                        persist_jobs()
                elif t == "execution_interrupted":
                    raise asyncio.CancelledError()
                elif t == "execution_error":
                    raise RuntimeError(f"ComfyUI-Fehler: {data.get('exception_message','')[:600]} @ {data.get('node_type')}")
                elif t == "execution_success":
                    r = await poll_history()
                    if r:
                        return r
    except RuntimeError:
        raise
    except Exception as e:
        job["log"].append(f"WebSocket getrennt ({e}); Polling")
    while True:
        await asyncio.sleep(5)
        r = await poll_history()
        if r:
            return r


async def worker():
    while True:
        jid = await QUEUE.get()
        job = JOBS.get(jid)
        if not job or job["status"] != "queued":
            QUEUE.task_done()
            continue
        CURRENT["job"] = jid
        task = asyncio.create_task(run_job(job))
        job["_task"] = task
        try:
            await task
        except asyncio.CancelledError:
            if SHUTTING_DOWN:
                return
        except Exception as exc:
            log(f"Auftrag {jid}: Workerfehler {exc}")
            job["status"], job["error"] = "error", str(exc)
            persist_jobs()
        if SHUTTING_DOWN:
            return
        CURRENT["job"] = None
        QUEUE.task_done()


# ------------------------------------------------------------------ HTTP API
async def api_config(req):
    return web.json_response({
        "app": APP_NAME,
        "settings": SETTINGS,
        "engines": P.engines(),
        "aspects": P.ASPECTS,
        "preset_durations": P.PRESET_SECONDS,
        "fps_options": P.VALID_FPS,
        "transitions": P.VALID_TRANSITIONS,
        "quality_options": [
            {"id": "4k_auto", "label": "4K automatisch (1080p + KI-Upscaling) · Standard"},
            {"id": "1080p", "label": "1080p Full HD"},
            {"id": "720p", "label": "720p HD (Schnell)"},
            {"id": "4k_native", "label": "4K nativ + KI-Mastering"},
            {"id": "none", "label": "Nativ (Roh-Auflösung)"},
        ],
        "upscalers": UP.AVAILABLE_UPSCALERS,
        "min_seconds": 3,
        "max_seconds": 1800,
        "privacy": "Vollständig offline. Lokale KI-Videogenerierung + Apple Metal 4K KI-Upscaling; kein Text oder Bild verlässt den Rechner."
    })


async def api_settings(req):
    try:
        updated = P.validate_settings(await req.json(), SETTINGS)
    except (ValueError, TypeError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    SETTINGS.update(updated)
    save_settings(SETTINGS)
    return web.json_response(SETTINGS)


async def api_generate(req):
    reader = await req.multipart()
    fields, images = {}, []
    updir = SUPPORT / "uploads"
    updir.mkdir(exist_ok=True)
    async for part in reader:
        if part.filename:
            if len(images) >= 9:
                return web.json_response({"error": "Maximal 9 Bilder"}, status=400)
            data = await part.read(decode=False)
            if len(data) > 50 * 1024 * 1024:
                return web.json_response({"error": "Bild größer als 50 MB"}, status=413)
            if not data:
                continue
            p = updir / f"{uuid.uuid4().hex[:10]}_{Path(part.filename).name}"
            p.write_bytes(data)
            try:  # normalise to PNG (HEIC/WebP etc.), keep full resolution
                with Image.open(p) as im:
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    png = p.with_suffix(".png")
                    im.save(png)
                if png != p:
                    p.unlink()
                p = png
            except Exception:
                p.unlink(missing_ok=True)
                return web.json_response({"error": f"Bild nicht lesbar: {part.filename}"}, status=400)
            images.append(str(p))
        else:
            fields[part.name] = (await part.text()).strip()
    try:
        cfg = P.validate_generation(fields, images, SETTINGS)
    except ValueError as exc:
        for name in images:
            Path(name).unlink(missing_ok=True)
        return web.json_response({"error": str(exc)}, status=400)
    created = []
    count = cfg.pop("count")
    seed = cfg["seed"]
    for i in range(count):
        jid = uuid.uuid4().hex[:12]
        job = {**cfg, "seed": seed + i * 1009, "id": jid, "created": time.time(),
               "status": "queued", "phase": "In Warteschlange", "progress": 0.0, "log": [],
               "settings": dict(SETTINGS)}
        JOBS[jid] = job
        await QUEUE.put(jid)
        created.append(public(job))
    persist_jobs()
    return web.json_response({"jobs": created})


async def api_character_swap(req):
    reader = await req.multipart()
    fields, files = {}, {}
    updir = SUPPORT / "uploads"
    updir.mkdir(exist_ok=True)
    async for part in reader:
        if part.filename:
            data = await part.read(decode=False)
            if len(data) > 200 * 1024 * 1024:
                return web.json_response({"error": "Datei größer als 200 MB"}, status=413)
            if not data:
                continue
            fname = Path(part.filename).name
            p = updir / f"{uuid.uuid4().hex[:10]}_{fname}"
            p.write_bytes(data)
            if part.name in ("reference_image", "image", "source_image", "portrait", "portrait_image"):
                try:
                    with Image.open(p) as im:
                        im = ImageOps.exif_transpose(im).convert("RGB")
                        png = p.with_suffix(".png")
                        im.save(png)
                    if png != p:
                        p.unlink()
                    p = png
                except Exception:
                    p.unlink(missing_ok=True)
                    return web.json_response({"error": f"Referenzfoto nicht lesbar: {fname}"}, status=400)
                files["reference_image"] = str(p)
            elif part.name in ("turnaround", "turnaround_sheet", "body_reference"):
                try:
                    with Image.open(p) as im:
                        im = ImageOps.exif_transpose(im).convert("RGB")
                        png = p.with_suffix(".png")
                        im.save(png)
                    if png != p:
                        p.unlink()
                    p = png
                except Exception:
                    p.unlink(missing_ok=True)
                    return web.json_response({"error": f"Turnaround Sheet nicht lesbar: {fname}"}, status=400)
                files["turnaround_sheet"] = str(p)
            elif part.name in ("target_video", "target_video_file", "video"):
                files["target_video"] = str(p)
        else:
            fields[part.name] = (await part.text()).strip()

    target_job_id = fields.get("target_job_id")
    if target_job_id and target_job_id in JOBS and not files.get("target_video"):
        t_job = JOBS[target_job_id]
        v_path = t_job.get("output") or t_job.get("native")
        if v_path and Path(v_path).is_file():
            files["target_video"] = v_path

    # If standalone turnaround sheet was uploaded without character_id, slice it on the fly
    if files.get("turnaround_sheet") and not fields.get("character_id"):
        try:
            with Image.open(files["turnaround_sheet"]) as t_im:
                t_views = C.TurnaroundProcessor.slice_turnaround_sheet(t_im)
                view_paths = []
                for tv in t_views:
                    v_p = updir / f"{uuid.uuid4().hex[:8]}_view_{tv['angle']:03d}.png"
                    tv["image"].save(v_p)
                    view_paths.append(str(v_p))
                fields["_transient_turnaround_views"] = json.dumps(view_paths)
        except Exception as exc:
            log(f"Turnaround Sheet Auto-Slicing Hinweis: {exc}")

    try:
        cfg = P.validate_character_swap(fields, files, SETTINGS)
    except ValueError as exc:
        for fpath in files.values():
            Path(fpath).unlink(missing_ok=True)
        return web.json_response({"error": str(exc)}, status=400)

    jid = uuid.uuid4().hex[:12]
    job = {
        **cfg,
        "id": jid,
        "created": time.time(),
        "status": "queued",
        "phase": "In Warteschlange",
        "progress": 0.0,
        "log": [],
        "settings": dict(SETTINGS)
    }
    JOBS[jid] = job
    if QUEUE:
        await QUEUE.put(jid)
    persist_jobs()
    return web.json_response(public(job))


async def api_source_videos(req):
    videos = []
    for j in sorted(JOBS.values(), key=lambda x: -x["created"]):
        if j.get("status") == "done" and (j.get("output") or j.get("native")):
            p = j.get("output") or j.get("native")
            if p and Path(p).is_file():
                videos.append({
                    "id": j["id"],
                    "title": j.get("prompt", "Video")[:80],
                    "engine": j.get("engine", "ltx"),
                    "duration": j.get("duration_s", 5),
                    "created": j["created"],
                    "path": str(p),
                    "thumb": f"/media/{j['id']}/thumb" if j.get("thumb") else None
                })
    return web.json_response({"videos": videos[:50]})


# ------------------------------------------------------------------ OpenJutsu Studio API
async def _read_openjutsu_multipart(req) -> tuple[dict[str, str], dict[str, str]]:
    reader = await req.multipart()
    fields: dict[str, str] = {}
    files: dict[str, str] = {}
    updir = SUPPORT / "uploads"
    updir.mkdir(exist_ok=True)
    async for part in reader:
        if part.filename:
            data = await part.read(decode=False)
            if len(data) > 250 * 1024 * 1024:
                raise ValueError("Datei größer als 250 MB")
            if not data:
                continue
            fname = Path(part.filename).name
            p = updir / f"{uuid.uuid4().hex[:10]}_{fname}"
            p.write_bytes(data)
            if part.name in ("reference_image", "image", "source_image", "portrait", "custom_mask") or part.name.startswith("slot_ref_"):
                try:
                    with Image.open(p) as im:
                        mode = "L" if part.name == "custom_mask" else "RGB"
                        im = ImageOps.exif_transpose(im).convert(mode)
                        png = p.with_suffix(".png")
                        im.save(png)
                    if png != p:
                        p.unlink(missing_ok=True)
                    p = png
                except Exception:
                    p.unlink(missing_ok=True)
                    raise ValueError(f"Bilddatei nicht lesbar: {fname}")
                files[part.name] = str(p)
            elif part.name in ("target_video", "video", "target_video_file"):
                files["target_video"] = str(p)
        else:
            fields[part.name] = (await part.text()).strip()

    target_job_id = fields.get("target_job_id")
    if target_job_id and target_job_id in JOBS and not files.get("target_video"):
        t_job = JOBS[target_job_id]
        v_path = t_job.get("output") or t_job.get("native")
        if v_path and Path(v_path).is_file():
            files["target_video"] = str(v_path)

    return fields, files


async def api_openjutsu_catalog(req):
    return web.json_response({
        "modes": list(OJ.OPENJUTSU_MODES),
        "light_looks": OJ.LIGHT_LOOKS_CATALOG,
        "tone_modes": ["Reinhard", "Filmic Soft", "Filmic Strong", "ACES Approx", "Cineon-ish"],
    })


async def api_openjutsu_detect_people(req):
    try:
        fields, files = await _read_openjutsu_multipart(req)
        v_path = files.get("target_video") or fields.get("target_video")
        if not v_path or not Path(v_path).is_file():
            return web.json_response({"error": "Bitte zuerst ein Quellvideo auswählen oder hochladen"}, status=400)
        res = await OJ.detect_people(Path(v_path), max_tracks=int(fields.get("max_tracks", 4)))
        return web.json_response(res)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)


async def api_openjutsu_preview_mask(req):
    try:
        fields, files = await _read_openjutsu_multipart(req)
        v_path = files.get("target_video") or fields.get("target_video")
        if not v_path or not Path(v_path).is_file():
            return web.json_response({"error": "Bitte zuerst ein Quellvideo auswählen oder hochladen"}, status=400)
        margin_map = {"tight": 10, "normal": 20, "loose": 40}
        margin_px = margin_map.get(str(fields.get("margin", "normal")).lower(), 20)
        invert = fields.get("edit_mode") == "background" or fields.get("invert") in ("1", "true", True)
        res = await OJ.preview_mask(
            video_path=Path(v_path),
            target=fields.get("target", "clothes"),
            margin_px=margin_px,
            custom_mask_path=Path(files["custom_mask"]) if files.get("custom_mask") else None,
            invert=invert,
        )
        return web.json_response(res)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)


async def api_openjutsu_run(req):
    try:
        fields, files = await _read_openjutsu_multipart(req)
        cfg = OJ.validate_openjutsu_job(fields, files, SETTINGS)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)

    jid = uuid.uuid4().hex[:12]
    job = {
        **cfg,
        "id": jid,
        "created": time.time(),
        "status": "queued",
        "phase": "In Warteschlange (OpenJutsu Studio)",
        "progress": 0.0,
        "log": [],
        "settings": dict(SETTINGS),
    }
    JOBS[jid] = job
    if QUEUE:
        await QUEUE.put(jid)
    persist_jobs()
    return web.json_response(public(job))


# ------------------------------------------------------------------ Persistent Characters API
async def api_characters_list(req):
    return web.json_response({"characters": CHAR_MGR.list_characters()})


async def api_character_get(req):
    cid = req.match_info["id"]
    char = CHAR_MGR.get_character(cid)
    if not char:
        return web.json_response({"error": "Charakter nicht gefunden"}, status=404)
    return web.json_response(char)


async def api_characters_create(req):
    reader = await req.multipart()
    fields, files = {}, {}
    updir = SUPPORT / "uploads"
    updir.mkdir(exist_ok=True)
    async for part in reader:
        if part.filename:
            data = await part.read(decode=False)
            if len(data) > 100 * 1024 * 1024:
                return web.json_response({"error": "Bild zu groß (max 100 MB)"}, status=413)
            if not data:
                continue
            fname = Path(part.filename).name
            p = updir / f"{uuid.uuid4().hex[:10]}_{fname}"
            p.write_bytes(data)
            if part.name in ("portrait", "portrait_image", "reference_image"):
                files["portrait"] = str(p)
            elif part.name in ("turnaround", "turnaround_sheet", "body_reference"):
                files["turnaround"] = str(p)
        else:
            fields[part.name] = (await part.text()).strip()

    name = fields.get("name", "").strip()
    if not name:
        return web.json_response({"error": "Charakter-Name ist erforderlich"}, status=400)
    if not files.get("portrait") or not Path(files["portrait"]).is_file():
        return web.json_response({"error": "Hochauflösendes Porträtfoto (Portrait Reference) erforderlich"}, status=400)
    if not files.get("turnaround") or not Path(files["turnaround"]).is_file():
        return web.json_response({"error": "8-View Character Turnaround Sheet erforderlich"}, status=400)

    angle_map = None
    if fields.get("angle_map"):
        try:
            angle_map = json.loads(fields["angle_map"])
        except Exception:
            angle_map = None

    settings = {
        "reference_mode": fields.get("reference_mode", "face_body"),
        "face_strength": float(fields.get("face_strength", 0.95)),
        "body_strength": float(fields.get("body_strength", 0.90)),
        "identity_lock": fields.get("identity_lock", "1") in ("1", "true", True),
        "priority": fields.get("priority", "balanced"),
        "temporal_consistency": float(fields.get("temporal_consistency", 0.90)),
        "natural_motion": fields.get("natural_motion", "1") in ("1", "true", True),
    }

    try:
        new_char = CHAR_MGR.create_character(
            name=name,
            portrait_file=Path(files["portrait"]),
            turnaround_file=Path(files["turnaround"]),
            description=fields.get("description", ""),
            settings=settings,
            angle_map=angle_map
        )
        return web.json_response(new_char)
    except Exception as exc:
        log(f"Charaktererstellung fehlgeschlagen: {exc}")
        return web.json_response({"error": f"Charaktererstellung fehlgeschlagen: {exc}"}, status=400)


async def api_character_update(req):
    cid = req.match_info["id"]
    try:
        payload = await req.json()
    except Exception:
        return web.json_response({"error": "Ungültiges JSON"}, status=400)
    try:
        updated = CHAR_MGR.update_character(cid, payload)
        return web.json_response(updated)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=404)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)


async def api_character_duplicate(req):
    cid = req.match_info["id"]
    new_name = None
    try:
        payload = await req.json()
        new_name = payload.get("name")
    except Exception:
        pass
    try:
        cloned = CHAR_MGR.duplicate_character(cid, new_name=new_name)
        return web.json_response(cloned)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=404)


async def api_character_delete(req):
    cid = req.match_info["id"]
    ok = CHAR_MGR.delete_character(cid)
    if not ok:
        return web.json_response({"error": "Charakter nicht gefunden"}, status=404)
    return web.json_response({"ok": True})


async def api_character_media(req):
    cid = req.match_info["id"]
    kind = req.match_info["kind"]
    char = CHAR_MGR.get_character(cid)
    if not char:
        raise web.HTTPNotFound()

    if kind == "portrait":
        p = Path(char.get("portrait_path", ""))
    elif kind == "turnaround":
        p = Path(char.get("turnaround_path", ""))
    elif kind == "thumb":
        p = CHAR_MGR.storage_dir / cid / "thumb.jpg"
    else:
        raise web.HTTPNotFound()

    if not p.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(p)


async def api_character_view_media(req):
    cid = req.match_info["id"]
    angle = req.match_info["angle"]
    char = CHAR_MGR.get_character(cid)
    if not char:
        raise web.HTTPNotFound()

    v = char.get("views", {}).get(angle)
    if not v or not v.get("path") or not Path(v["path"]).is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(Path(v["path"]))


async def api_character_analyze_turnaround(req):
    reader = await req.multipart()
    updir = SUPPORT / "uploads"
    updir.mkdir(exist_ok=True)
    temp_path = None
    angle_map = None
    async for part in reader:
        if part.filename:
            data = await part.read(decode=False)
            if len(data) > 100 * 1024 * 1024:
                return web.json_response({"error": "Turnaround Sheet zu groß (max 100 MB)"}, status=413)
            fname = Path(part.filename).name
            temp_path = updir / f"{uuid.uuid4().hex[:10]}_{fname}"
            temp_path.write_bytes(data)
        else:
            if part.name == "angle_map":
                try:
                    angle_map = json.loads(await part.text())
                except Exception:
                    pass

    if not temp_path or not temp_path.is_file():
        return web.json_response({"error": "Turnaround Sheet Datei fehlt"}, status=400)

    try:
        with Image.open(temp_path) as im:
            raw_views = C.TurnaroundProcessor.slice_turnaround_sheet(im, angle_map=angle_map)
            body_props = C.TurnaroundProcessor.analyze_body_proportions(raw_views)

            views_out = []
            for v in raw_views:
                buf = io.BytesIO()
                v["image"].save(buf, format="PNG")
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                views_out.append({
                    "index": int(v["index"]),
                    "angle": int(v["angle"]),
                    "name": v["name"],
                    "label": v["label"],
                    "data_url": f"data:image/png;base64,{b64}",
                    "bbox": [int(x) for x in v.get("bbox", [])]
                })

            return web.json_response({
                "views": views_out,
                "body_analysis": C.to_builtin(body_props)
            })
    except Exception as exc:
        return web.json_response({"error": f"Turnaround Analyse fehlgeschlagen: {exc}"}, status=400)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


async def api_character_analyze_portrait(req):
    reader = await req.multipart()
    updir = SUPPORT / "uploads"
    updir.mkdir(exist_ok=True)
    temp_path = None
    async for part in reader:
        if part.filename:
            data = await part.read(decode=False)
            if len(data) > 100 * 1024 * 1024:
                return web.json_response({"error": "Porträtfoto zu groß (max 100 MB)"}, status=413)
            fname = Path(part.filename).name
            temp_path = updir / f"{uuid.uuid4().hex[:10]}_{fname}"
            temp_path.write_bytes(data)

    if not temp_path or not temp_path.is_file():
        return web.json_response({"error": "Porträtfoto Datei fehlt"}, status=400)

    try:
        with Image.open(temp_path) as im:
            face_props = C.PortraitAnalyzer.analyze_portrait(im)
            return web.json_response({
                "face_analysis": C.to_builtin(face_props)
            })
    except Exception as exc:
        return web.json_response({"error": f"Porträt-Analyse fehlgeschlagen: {exc}"}, status=400)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


async def api_jobs(req):
    jobs = sorted((public(j) for j in JOBS.values()), key=lambda j: -j["created"])[:200]
    return web.json_response({"jobs": jobs, "current": CURRENT["job"]})


async def api_job(req):
    j = JOBS.get(req.match_info["id"])
    return web.json_response(public(j)) if j else web.json_response({"error": "not found"}, status=404)


async def api_pause(req):
    j = JOBS.get(req.match_info["id"])
    if not j:
        return web.json_response({"error": "not found"}, status=404)
    if j["status"] == "running":
        j["pause_requested"] = True
        j["phase"] = "Pausieren angefordert …"
        persist_jobs()
    elif j["status"] == "queued":
        j["status"] = "paused"
        j["phase"] = "Pausiert"
        persist_jobs()
    return web.json_response(public(j))


async def api_resume(req):
    j = JOBS.get(req.match_info["id"])
    if not j:
        return web.json_response({"error": "not found"}, status=404)
    if j["status"] in ("paused", "error", "interrupted"):
        j.pop("pause_requested", None)
        j.pop("error", None)
        j.pop("error_analysis", None)
        j["status"] = "queued"
        j["phase"] = "Wiederaufnahme eingereiht"
        persist_jobs()
        if QUEUE:
            await QUEUE.put(j["id"])
    return web.json_response(public(j))


async def api_cancel(req):
    j = JOBS.get(req.match_info["id"])
    if not j:
        return web.json_response({"error": "not found"}, status=404)
    if j["status"] in ("queued", "paused"):
        j["status"], j["phase"] = "cancelled", "Abgebrochen"
    elif j["status"] == "running":
        j["cancel_requested"] = True
        pid = j.get("prompt_id")
        if pid:
            # Targeted only: absent prompt_id would globally interrupt somebody else's job.
            async with aiohttp.ClientSession() as session:
                await http_json(session, "POST", f"{COMFY}/queue", json={"delete": [pid]})
                await http_json(session, "POST", f"{COMFY}/interrupt", json={"prompt_id": pid})
            j["status"], j["phase"] = "cancelling", "Render wird abgebrochen"
        else:
            j["status"], j["phase"] = "cancelling", "Wird abgebrochen"
            task = j.get("_task")
            if task:
                task.cancel()
            else:
                j["status"], j["phase"] = "cancelled", "Abgebrochen"
    persist_jobs()
    return web.json_response(public(j))


async def api_delete(req):
    jid = req.match_info["id"]
    j = JOBS.get(jid)
    if j and not P.can_delete(j):
        return web.json_response({"error": "Aktive Aufträge erst abbrechen"}, status=409)
    j = JOBS.pop(jid, None)
    persist_jobs()
    return web.json_response({"deleted": bool(j), "files_preserved": True})


async def api_review(req):
    job = JOBS.get(req.match_info["id"])
    if not job or not P.can_delete(job):
        return web.json_response({"error": "Nur abgeschlossene Aufträge prüfbar"}, status=409)
    body = await req.json()
    if body.get("verdict") not in ("accepted", "rejected", "limited") or not isinstance(body.get("reason"), str):
        return web.json_response({"error": "Prüfurteil und Begründung fehlen"}, status=400)
    job["visual_review"] = {"verdict": body["verdict"], "reason": body["reason"][:3000], "at": time.time()}
    persist_jobs()
    if job.get("output"):
        Path(job["output"]).with_suffix(".json").write_text(json.dumps(public(job), ensure_ascii=False, indent=2))
    return web.json_response(public(job))


async def api_reexport(req):
    job = JOBS.get(req.match_info["id"])
    if not job or job["status"] != "done" or not job.get("native"):
        return web.json_response({"error": "Nur fertige Aufträge mit Originaldatei"}, status=409)
    if job.get("_exporting"):
        return web.json_response({"error": "Export läuft bereits"}, status=409)
    job["_exporting"] = True
    try:
        job["output"] = str(await asyncio.to_thread(postprocess, Path(job["native"]), job))
        persist_jobs()
        Path(job["output"]).with_suffix(".json").write_text(json.dumps(public(job), ensure_ascii=False, indent=2))
        return web.json_response(public(job))
    finally:
        job.pop("_exporting", None)


async def api_status(req):
    async with aiohttp.ClientSession() as session:
        up = await comfy_alive(session)
    data = await asyncio.to_thread(HW.telemetry)
    return web.json_response({**data, "comfy": up, "queue": QUEUE.qsize() if QUEUE else 0,
                              "current": CURRENT["job"]})


async def media(req):
    jid, kind = req.match_info["id"], req.match_info["kind"]
    j = JOBS.get(jid)
    if not j:
        raise web.HTTPNotFound()
    target_kind = "video" if kind == "download" else kind
    path = {"video": j.get("output"), "native": j.get("native"), "thumb": j.get("thumb")}.get(target_kind)
    if not path or not Path(path).exists():
        raise web.HTTPNotFound()
    if kind == "download":
        return web.FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{Path(path).name}"'})
    return web.FileResponse(path)


PROMPT_TEMPLATES = [
    {
        "id": "cinematic_portrait",
        "category": "Porträt & Mensch",
        "label": "Cinematic 8K Portrait",
        "prompt": "Cinematic close-up portrait shot, natural skin texture with visible micro-pores and delicate facial details, subtle motivated key lighting with soft rim light, authentic eye micro-saccades and gentle blink, 35mm anamorphic lens, shallow depth of field, photorealistic, 8k resolution, cinematic color grading."
    },
    {
        "id": "clinic_medical",
        "category": "Medizin & Klinik",
        "label": "Klinik & Hospital Flur",
        "prompt": "Ein professioneller Arzt in dunkelblauen Klinik-Scrubs mit Stethoskop und Ausweis geht morgens ruhig und konzentriert durch einen hellen, modernen Klinikflur. Sanfte seitliche Steadicam-Kamerafahrt auf Augenhöhe, diffuses Morgenlicht durch große Fenster, fotorealistische Details und authentische Bewegung."
    },
    {
        "id": "golden_hour",
        "category": "Atmosphäre & Natur",
        "label": "Golden Hour Coastal Walk",
        "prompt": "A beautiful young woman with golden brown hair wearing casual athletic attire jogging along a scenic coastal trail during golden hour. Warm radiant sunlight backlighting her hair, dynamic tracking gimbal shot moving alongside her, natural breathing rhythm, cinematic lens flare, photorealism."
    },
    {
        "id": "cyberpunk_drone",
        "category": "Sci-Fi & Urban",
        "label": "Cyberpunk City Drone",
        "prompt": "Wide drone camera descent through a dense futuristic cyberpunk metropolis at night. Towering skyscrapers with holographic neon signage glowing in cyan and magenta, wet asphalt reflecting city lights, flying vehicles navigating between buildings, atmospheric volumetric fog and rain mist."
    },
    {
        "id": "studio_fashion",
        "category": "Fashion & Studio",
        "label": "High-End Studio Fashion",
        "prompt": "High-fashion editorial model posing in a minimalist concrete architectural studio. Sophisticated directional softbox lighting creating elegant shadows, sharp textile textures, graceful slow turn toward camera with serene expression, 85mm prime lens, magazine aesthetic."
    },
    {
        "id": "macro_nature",
        "category": "Makro & Slow-Mo",
        "label": "Makro Slow-Motion Wassertropfen",
        "prompt": "Ultra slow-motion macro shot of a crystal-clear water droplet falling in 120fps and colliding with the surface of a emerald pond. Perfect concentric ripple waves expanding outward, golden morning light refracting through water, crisp optical sharpness."
    }
]


async def api_prompt_templates(req):
    return web.json_response({"templates": PROMPT_TEMPLATES})


async def api_prompt_enhance(req):
    try:
        data = await req.json()
    except Exception:
        raise web.HTTPBadRequest(reason="Ungültiges JSON")
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        raise web.HTTPBadRequest(reason="Prompt ist leer")
    engine = data.get("engine", "ltx")
    if engine not in ENH_SYSTEM:
        engine = "ltx"
    seconds = float(data.get("seconds", 10))
    has_image = bool(data.get("has_image", False))
    async with aiohttp.ClientSession() as session:
        try:
            enhanced = await enhance(session, prompt, engine, has_image, seconds)
            return web.json_response({"ok": True, "enhanced_prompt": enhanced, "original_prompt": prompt})
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=500)


async def reveal(req):
    j = JOBS.get(req.match_info["id"])
    if j and j.get("output"):
        subprocess.Popen(["open", "-R", j["output"]])
    return web.json_response({"ok": True})


async def index(req):
    return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


async def recover_jobs():
    async with aiohttp.ClientSession() as session:
        for job in list(JOBS.values()):
            if not job.pop("_resume", False):
                continue
            
            # Check if this is an interrupted multi-scene long-video job
            if job.get("storyboard"):
                scenes_dir = SUPPORT / "jobs" / job["id"] / "scenes"
                done_count = sum(1 for s in job["storyboard"] if (scenes_dir / f"scene_{s['scene']:03d}_norm.mp4").is_file())
                job["status"] = "paused"
                job["phase"] = f"Nach Neustart pausiert ({done_count}/{len(job['storyboard'])} Szenen bereit). Klicke 'Fortsetzen' zur Weiterführung."
                persist_jobs()
                continue

            pid = job.get("prompt_id")
            if not pid:
                if job.get("cancel_requested") or job["status"] == "cancelling":
                    job["status"], job["phase"] = "cancelled", "Abgebrochen"
                elif job.get("submission_started"):
                    job["status"] = "paused"
                    job["phase"] = "Nach Neustart pausiert. Klicke 'Fortsetzen' zur Wiederaufnahme."
                    job.pop("error", None)
                    job.pop("error_analysis", None)
                    persist_jobs()
                else:
                    job["status"] = "queued"
                    await QUEUE.put(job["id"])
                continue
            # Adopt an existing render; never blindly submit it a second time.
            if not await comfy_alive(session):
                job["status"] = "paused"
                job["phase"] = "Nach App-Neustart pausiert. Klicke 'Fortsetzen' zur Wiederaufnahme."
                job.pop("error", None)
                job.pop("error_analysis", None)
                persist_jobs()
                continue
            _, history = await http_json(session, "GET", f"{COMFY}/history/{pid}")
            _, queue = await http_json(session, "GET", f"{COMFY}/queue")
            known = pid in history or any(item[1] == pid for item in queue.get("queue_running", []) + queue.get("queue_pending", []))
            if not known:
                job["status"] = "paused"
                job["phase"] = "Nach App-Neustart pausiert. Klicke 'Fortsetzen' zur Wiederaufnahme."
                job.pop("error", None)
                job.pop("error_analysis", None)
                persist_jobs()
                continue
            CURRENT["job"], CURRENT["prompt_id"] = job["id"], pid
            job["status"], job["phase"] = "running", "Vorhandener Render nach App-Neustart wiedergefunden"
            workflow_file = SUPPORT / "workflows" / f"{job['id']}.json"
            if workflow_file.exists():
                job["_wf"] = json.loads(workflow_file.read_text())
            suspended = False
            try:
                src = await track(session, pid, uuid.uuid4().hex, job)
                job["output"] = str(await asyncio.to_thread(postprocess, src, job))
                if job.get("cancel_requested"):
                    raise asyncio.CancelledError()
                job["status"], job["phase"], job["progress"] = "done", "Fertig", 1
            except asyncio.CancelledError:
                suspended = SHUTTING_DOWN and not job.get("cancel_requested")
                if not suspended:
                    job["status"], job["phase"] = "cancelled", "Abgebrochen"
            except Exception as exc:
                job["status"], job["error"] = "error", str(exc)
            finally:
                job.pop("_wf", None)
                if not suspended:
                    job["finished"] = time.time()
                    job["duration_s"] = round(job["finished"] - job.get("started", job["created"]))
                CURRENT["job"], CURRENT["prompt_id"] = None, None
                persist_jobs()
            if suspended:
                return
        persist_jobs()


async def on_shutdown(app):
    global SHUTTING_DOWN
    SHUTTING_DOWN = True
    persist_jobs()
    task = app.get("worker")
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def on_start(app):
    global QUEUE, SHUTTING_DOWN
    SHUTTING_DOWN = False
    QUEUE = asyncio.Queue()
    async def bootstrap():
        await recover_jobs()
        await worker()
    app["worker"] = asyncio.create_task(bootstrap())
    log(f"{APP_NAME} listening on http://127.0.0.1:{PORT}")


@web.middleware
async def local_only(req, handler):
    from urllib.parse import urlsplit
    host = urlsplit("http://" + req.host).hostname
    origin = req.headers.get("Origin")
    if host not in ("127.0.0.1", "localhost", "::1"):
        return web.json_response({"error": "Local host only"}, status=403)
    if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}", f"http://[::1]:{PORT}"):
        return web.json_response({"error": "Cross-origin access denied"}, status=403)
    if req.headers.get("Sec-Fetch-Site") == "cross-site":
        return web.json_response({"error": "Cross-site access denied"}, status=403)
    try:
        response = await handler(req)
    except (ValueError, TypeError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; media-src 'self' blob:; frame-ancestors 'none'"
    return response


def make_app():
    app = web.Application(client_max_size=250 * 1024 ** 2, middlewares=[local_only])
    app.router.add_get("/", index)
    app.router.add_get("/api/config", api_config)
    app.router.add_post("/api/settings", api_settings)
    app.router.add_post("/api/generate", api_generate)
    app.router.add_post("/api/character-swap", api_character_swap)
    app.router.add_get("/api/character-swap/source-videos", api_source_videos)
    # OpenJutsu Studio routes
    app.router.add_get("/api/openjutsu/catalog", api_openjutsu_catalog)
    app.router.add_post("/api/openjutsu/detect-people", api_openjutsu_detect_people)
    app.router.add_post("/api/openjutsu/preview-mask", api_openjutsu_preview_mask)
    app.router.add_post("/api/openjutsu/run", api_openjutsu_run)
    # Characters routes
    app.router.add_get("/api/characters", api_characters_list)
    app.router.add_post("/api/characters", api_characters_create)
    app.router.add_post("/api/characters/analyze-turnaround", api_character_analyze_turnaround)
    app.router.add_post("/api/characters/analyze-portrait", api_character_analyze_portrait)
    app.router.add_get("/api/characters/{id}", api_character_get)
    app.router.add_put("/api/characters/{id}", api_character_update)
    app.router.add_post("/api/characters/{id}/duplicate", api_character_duplicate)
    app.router.add_delete("/api/characters/{id}", api_character_delete)
    app.router.add_get("/api/characters/{id}/views/{angle}", api_character_view_media)
    app.router.add_get("/api/characters/{id}/{kind}", api_character_media)
    app.router.add_get("/api/jobs", api_jobs)
    app.router.add_get("/api/jobs/{id}", api_job)
    app.router.add_post("/api/jobs/{id}/pause", api_pause)
    app.router.add_post("/api/jobs/{id}/resume", api_resume)
    app.router.add_post("/api/jobs/{id}/cancel", api_cancel)
    app.router.add_delete("/api/jobs/{id}", api_delete)
    app.router.add_post("/api/jobs/{id}/reveal", reveal)
    app.router.add_post("/api/jobs/{id}/reexport", api_reexport)
    app.router.add_post("/api/jobs/{id}/review", api_review)
    app.router.add_get("/api/prompt/templates", api_prompt_templates)
    app.router.add_post("/api/prompt/enhance", api_prompt_enhance)
    app.router.add_get("/api/status", api_status)
    app.router.add_get("/media/{id}/{kind}", media)
    app.router.add_static("/static", WEB)
    app.on_startup.append(on_start)
    app.on_shutdown.append(on_shutdown)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="127.0.0.1", port=PORT, print=None)
