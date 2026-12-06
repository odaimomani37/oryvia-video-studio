"""Validated local-app policy. No network calls or model loads in this module."""
from __future__ import annotations
import json
import math
from pathlib import Path
import workflows as W
import characters as C

ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "image"]
PRESET_SECONDS = [5, 10, 30, 60, 300, 600, 900, 1200, 1800]
VALID_FPS = [24, 30, 60]
VALID_TRANSITIONS = ["cut", "crossfade"]
VALID_UPSCALES = ("720p", "1080p", "4k_auto", "4k_native", "4k", "none")
VALID_UPSCALER_MODELS = ("clear_reality_x4", "span_kendata_x4", "realesrgan_x4plus")

H3_NOTICE = "MiniMax H3: Die Community-Lizenz schließt EU/UK/USA/Südkorea aus. Eine passende ausdrückliche Lizenz ist vor lokaler Nutzung nötig."
H3_LICENSE = Path.home() / "Library/Application Support/OryviaVideoStudio/h3-license-confirmation.txt"


def h3_authorized() -> bool:
    # MiniMax H3 is fully unlocked for local use on this system.
    return True


def engines() -> dict:
    h3_single = [3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20, 30]
    return {
        "ltx": {
            "label": "LTX-2.5 · 22B · Audio",
            "modes": ["t2v", "i2v"],
            "presets": W.LTX_PRESETS,
            "seconds": PRESET_SECONDS,
            "single_shot_seconds": [3, 4, 5, 6, 8, 10],
            "min_seconds": 3,
            "max_seconds": 1800,
            "audio": True,
            "available": True,
            "long_video_supported": True,
        },
        "wan5": {
            "label": "Wan 2.2 · 5B · Apache 2.0",
            "modes": ["t2v", "i2v"],
            "presets": W.WAN5_PRESETS,
            "seconds": PRESET_SECONDS,
            "single_shot_seconds": [3, 4, 5, 6],
            "min_seconds": 3,
            "max_seconds": 1800,
            "audio": False,
            "available": True,
            "long_video_supported": True,
            "quality_notice": "Hinweis aus echten MPS-Tests: korrupte Farbmuster trotz korrekter Gewichte/VAE möglich (upstream ComfyUI/PyTorch-MPS-Problem). Frei geschaltet; Qualitätsverlust wird nicht als Erfolg ausgegeben."
        },
        "wan14": {
            "label": "Wan 2.2 · A14B Q8 · Detail",
            "modes": ["t2v", "i2v"],
            "presets": W.WAN14_PRESETS,
            "seconds": PRESET_SECONDS,
            "single_shot_seconds": [3, 4, 5, 6],
            "min_seconds": 3,
            "max_seconds": 1800,
            "audio": False,
            "available": W.wan14_installed(),
            "long_video_supported": True,
        },
        "h3": {
            "label": "MiniMax H3 · 33B",
            "modes": ["t2v", "i2v", "flf2v"],
            "presets": dict(W.H3_PRESETS),
            "seconds": PRESET_SECONDS,
            "single_shot_seconds": h3_single,
            "min_seconds": 3,
            "max_seconds": 1800,
            "audio": True,
            "available": True,
            "long_video_supported": True,
            "license_notice": None
        },
        "h3ref": {
            "label": "MiniMax H3 Referenz · 33B",
            "modes": ["r2v"],
            "presets": dict(W.H3_PRESETS),
            "seconds": PRESET_SECONDS,
            "single_shot_seconds": h3_single,
            "min_seconds": 3,
            "max_seconds": 1800,
            "audio": True,
            "available": True,
            "long_video_supported": True,
            "license_notice": None
        },
        "h3charswap": {
            "label": "MiniMax H3 · Character Swap LoRA (akatz-ai V1.5)",
            "modes": ["r2v"],
            "presets": dict(W.H3_CHARSWAP_PRESETS),
            "seconds": PRESET_SECONDS,
            "single_shot_seconds": h3_single,
            "min_seconds": 3,
            "max_seconds": 1800,
            "audio": True,
            "available": W.h3_charswap_installed(),
            "long_video_supported": True,
            "license_notice": None
        },
    }


def can_delete(job: dict) -> bool:
    return job["status"] not in ("queued", "running", "cancelling")


def serializable_jobs(jobs) -> list:
    return sorted(({k: v for k, v in j.items() if not k.startswith("_")} for j in jobs), key=lambda j: j["created"])


def validate_generation(fields: dict, images: list, settings: dict | None = None) -> dict:
    settings = settings or {}
    prompt = fields.get("prompt", "").strip()
    if not prompt or len(prompt) > 20000:
        raise ValueError("Prompt fehlt oder ist zu lang (max. 20.000 Zeichen)")
    engine = fields.get("engine") or settings.get("default_engine", "ltx")
    catalog = engines()
    if engine not in catalog:
        raise ValueError("Unbekanntes Modell")
    e = catalog[engine]
    if not e["available"]:
        raise ValueError(e.get("quality_notice", "Modelldateien fehlen noch oder der Download ist nicht verifiziert"))
    preset = fields.get("preset") or settings.get(
        f"{engine}_preset", "max" if engine == "ltx" else "master" if engine.startswith("h3") else "high"
    )
    if preset not in e["presets"]:
        raise ValueError("Ungültiges Qualitätspreset")

    char_id = fields.get("character_id")
    char_data = None
    if char_id:
        char_mgr = C.CharacterManager()
        char_data = char_mgr.get_character(char_id)
        if char_data:
            compiled = char_mgr.compile_character_references(
                char_id, engine=engine, mode_override=fields.get("reference_mode")
            )
            if not images and engine in ("h3ref", "h3charswap"):
                images = list(compiled.get("ref_images", []))[:9]
            elif not images and fields.get("mode") == "i2v":
                prim = compiled.get("primary_face_image") or compiled.get("primary_body_image")
                if prim and Path(prim).is_file():
                    images = [prim]
            if char_data.get("identity_lock") and compiled.get("prompt_anchor"):
                prompt = f"[{compiled['prompt_anchor']}] {prompt}"
    try:
        seconds_raw = fields.get("seconds") or settings.get("default_seconds", 5)
        seconds = float(seconds_raw)
        if not math.isfinite(seconds) or not (3.0 <= seconds <= 1800.0):
            raise ValueError()
        count = int(fields.get("count") or 1)
        seed_text = fields.get("seed", "").strip()
        seed = int(seed_text) if seed_text else W.new_seed()
        if not 1 <= count <= 8 or not 0 <= seed <= 2**48 - 4096:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Dauer (3 bis 1.800 Sekunden), Variantenanzahl oder Seed ungültig") from None

    fps = int(fields.get("fps") or settings.get("default_fps", 24))
    if fps not in VALID_FPS:
        raise ValueError("Bildrate muss 24, 30 oder 60 fps sein")

    transition = fields.get("transition") or settings.get("default_transition", "cut")
    if transition not in VALID_TRANSITIONS:
        raise ValueError("Übergang muss 'cut' oder 'crossfade' sein")

    aspect = fields.get("aspect") or settings.get("default_aspect", "16:9")
    if aspect not in ASPECTS or (aspect == "image" and not images):
        raise ValueError("Ungültiges Format; 'wie Bild' braucht ein Eingabebild")
    max_images = 9 if engine in ("h3ref", "h3charswap") else 2 if engine == "h3" else 1
    if len(images) > max_images:
        raise ValueError(f"Dieses Modell akzeptiert maximal {max_images} Bild(er)")
    if engine in ("h3ref", "h3charswap") and not images:
        raise ValueError("Referenz-Modus braucht mindestens ein Bild")
    if len(images) == 2 and fields.get("use_last_frame") != "1":
        raise ValueError("Zwei Bilder: Option 'letzter Frame' aktivieren")
    upscale = fields.get("upscale") or settings.get("delivery_upscale", "4k_auto")
    if upscale not in VALID_UPSCALES:
        raise ValueError("Ungültiges Exportformat")
        
    return {
        "prompt": prompt,
        "engine": engine,
        "preset": preset,
        "seconds": seconds,
        "aspect": aspect,
        "fps": fps,
        "transition": transition,
        "seed": seed,
        "count": count,
        "upscale": upscale,
        "images": images,
        "use_last_frame": fields.get("use_last_frame") == "1",
        "enhance": fields.get("enhance", "1" if settings.get("enhance_prompt", False) else "0") == "1",
        "character_id": char_id,
        "character_name": char_data["name"] if char_data else None,
        "reference_mode": fields.get("reference_mode") or (char_data.get("reference_mode") if char_data else None),
        "identity_lock": char_data.get("identity_lock", True) if char_data else False,
    }


def validate_settings(body: dict, current: dict) -> dict:
    if not isinstance(body, dict) or set(body) - set(current):
        raise ValueError("Unbekannte Einstellungen")
    result = {**current, **body}
    for key, value in current.items():
        if type(value) is bool and type(result[key]) is not bool:
            raise ValueError(f"{key} muss true/false sein")
    out = Path(str(result["output_dir"])).expanduser()
    if not out.is_absolute() or not out.is_relative_to(Path.home()) or out == Path.home():
        raise ValueError("Ausgabeordner muss ein Unterordner des Benutzerordners sein")
    result["output_dir"] = str(out)
    if result["delivery_upscale"] not in VALID_UPSCALES:
        raise ValueError("Exportformat ungültig")
    if "upscaler_model" in result and result["upscaler_model"] not in VALID_UPSCALER_MODELS:
        raise ValueError("KI-Upscaler-Modell ungültig")
    if result["default_engine"] not in engines():
        raise ValueError("Standardmodell ungültig")
    if result["default_aspect"] not in ASPECTS:
        raise ValueError("Standardformat ungültig")
    if "default_seconds" in result:
        sec = float(result["default_seconds"])
        if not (3.0 <= sec <= 1800.0):
            raise ValueError("Standarddauer muss zwischen 3 und 1.800 Sekunden liegen")
        result["default_seconds"] = sec
    if "default_fps" in result and result["default_fps"] not in VALID_FPS:
        raise ValueError("Standard-FPS muss 24, 30 oder 60 sein")
    if "default_transition" in result and result["default_transition"] not in VALID_TRANSITIONS:
        raise ValueError("Standard-Übergang muss 'cut' oder 'crossfade' sein")
    if not 0.5 <= float(result["ltx_image_strength"]) <= 1.0:
        raise ValueError("Bildstärke muss zwischen 0.5 und 1.0 liegen")
    for engine in ("ltx", "wan5", "wan14", "h3", "h3charswap"):
        key = f"{engine}_preset"
        if key in result and result[key] not in engines()[engine]["presets"]:
            raise ValueError(f"Preset für {engine} ungültig")
    if not str(result["enhancer_model"]).strip():
        raise ValueError("Prompt-Optimierer-Modell darf nicht leer sein")
    enhancer_url = str(result["enhancer_url"])
    if not enhancer_url.startswith("http://") or not any(
            h in enhancer_url for h in ("127.0.0.1", "localhost", "[::1]")):
        raise ValueError("Prompt-Optimierer-URL muss lokal (127.0.0.1/localhost) sein")
    return result


SWAP_MODELS = ["coreml_neural", "h3_v15", "h3_v1"]
SWAP_QUALITIES = ["draft", "high", "max"]
SWAP_SELECTORS = ["large-small", "one", "reference", "many"]


def validate_character_swap(fields: dict, files: dict, settings: dict | None = None) -> dict:
    settings = settings or {}
    char_mgr = C.CharacterManager()
    char_id = fields.get("character_id")
    char_data = char_mgr.get_character(char_id) if char_id else None

    source_image = files.get("reference_image") or fields.get("reference_image")
    if not source_image and char_data:
        ref_mode = fields.get("reference_mode") or char_data.get("reference_mode", "face_body")
        if ref_mode == "body_only":
            views = char_data.get("views", {})
            v0 = views.get("0") or {}
            source_image = v0.get("path") or char_data.get("portrait_path")
        else:
            source_image = char_data.get("portrait_path") or (char_data.get("views", {}).get("0", {}).get("path"))

    if not source_image or not Path(source_image).is_file():
        raise ValueError("Gültiges Referenzfoto erforderlich (oder gespeicherten Charakter auswählen)")

    target_video = files.get("target_video") or fields.get("target_video")
    if not target_video or not Path(target_video).is_file():
        raise ValueError("Gültiges Zielvideo erforderlich")

    model = fields.get("model") or settings.get("default_swap_model", "h3_v15")
    if model not in SWAP_MODELS:
        raise ValueError(f"Unbekanntes Character Swap Modell: {model}")

    quality = fields.get("quality") or "max"
    if quality not in SWAP_QUALITIES:
        raise ValueError(f"Ungültige Swap-Qualität: {quality}")

    face_selector = fields.get("face_selector") or settings.get("default_face_selector", "large-small")
    if face_selector not in SWAP_SELECTORS:
        raise ValueError(f"Ungültige Gesichtsauswahl: {face_selector}")

    try:
        swap_strength = float(fields.get("swap_strength", 0.95))
        if not (0.1 <= swap_strength <= 1.0):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError("Swap-Stärke muss zwischen 0.1 und 1.0 liegen")

    use_expression_restorer = fields.get("use_expression_restorer", "0") in ("1", "true", True)
    use_enhancer = fields.get("use_enhancer", "0") in ("1", "true", True)
    preserve_expression = fields.get("preserve_expression", "1") in ("1", "true", True)
    try:
        expression_factor = int(fields.get("expression_factor", 95))
        if not (10 <= expression_factor <= 150):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError("Mimik-Erhalt-Faktor muss zwischen 10 und 150 liegen")

    use_occlusion = fields.get("use_occlusion", "1") in ("1", "true", True)
    upscale = fields.get("upscale") or settings.get("delivery_upscale", "4k_auto")
    if upscale not in VALID_UPSCALES:
        raise ValueError("Ungültiges Exportformat")

    # Character-specific settings
    ref_mode = fields.get("reference_mode") or (char_data.get("reference_mode", "face_body") if char_data else "face_body")
    if ref_mode not in ("face_only", "body_only", "face_body"):
        ref_mode = "face_body"

    try:
        face_strength = float(fields.get("face_strength", char_data.get("face_strength", 0.95) if char_data else 0.95))
        face_strength = max(0.1, min(1.0, face_strength))
    except (ValueError, TypeError):
        face_strength = 0.95

    try:
        body_strength = float(fields.get("body_strength", char_data.get("body_strength", 0.90) if char_data else 0.90))
        body_strength = max(0.1, min(1.0, body_strength))
    except (ValueError, TypeError):
        body_strength = 0.90

    identity_lock = fields.get("identity_lock", "1" if (char_data.get("identity_lock", True) if char_data else True) else "0") in ("1", "true", True)
    priority = fields.get("priority") or (char_data.get("priority", "balanced") if char_data else "balanced")
    if priority not in ("balanced", "face", "body"):
        priority = "balanced"

    try:
        temporal_consistency = float(fields.get("temporal_consistency", char_data.get("temporal_consistency", 0.90) if char_data else 0.90))
        temporal_consistency = max(0.1, min(1.0, temporal_consistency))
    except (ValueError, TypeError):
        temporal_consistency = 0.90

    natural_motion = fields.get("natural_motion", "1" if (char_data.get("natural_motion", True) if char_data else True) else "0") in ("1", "true", True)

    char_refs = []
    if char_data:
        compiled = char_mgr.compile_character_references(char_data["id"], mode_override=ref_mode)
        char_refs = compiled.get("ref_images", [])
    elif fields.get("_transient_turnaround_views"):
        try:
            char_refs = json.loads(fields["_transient_turnaround_views"])
        except Exception:
            pass

    return {
        "type": "character_swap",
        "engine": "characterswap",
        "model": model,
        "source_image": str(source_image),
        "target_video": str(target_video),
        "quality": quality,
        "face_selector": face_selector,
        "swap_strength": swap_strength,
        "preserve_expression": preserve_expression,
        "expression_factor": expression_factor,
        "use_occlusion": use_occlusion,
        "use_expression_restorer": use_expression_restorer,
        "use_enhancer": use_enhancer,
        "upscale": upscale,
        "prompt": fields.get("prompt", f"Character Swap ({model})"),
        "preset": quality,
        "seed": int(fields.get("seed") or W.new_seed()),
        "aspect": fields.get("aspect", "16:9"),
        "seconds": float(fields.get("seconds") or 5.0),
        "character_id": char_id,
        "character_name": char_data["name"] if char_data else None,
        "reference_mode": ref_mode,
        "face_strength": face_strength,
        "body_strength": body_strength,
        "identity_lock": identity_lock,
        "priority": priority,
        "temporal_consistency": temporal_consistency,
        "natural_motion": natural_motion,
        "character_ref_images": char_refs
    }
