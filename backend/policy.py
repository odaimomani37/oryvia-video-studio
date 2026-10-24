"""Validated local-app policy. No network calls or model loads in this module."""
from __future__ import annotations
import math
from pathlib import Path
import workflows as W

ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "image"]
H3_NOTICE = "MiniMax H3: Die Community-Lizenz schließt EU/UK/USA/Südkorea aus. Eine passende ausdrückliche Lizenz ist vor lokaler Nutzung nötig."
H3_LICENSE = Path.home() / "Library/Application Support/OryviaVideoStudio/h3-license-confirmation.txt"


def h3_authorized() -> bool:
    # Explicit user-supplied written confirmation, never inferred from location, installed weights or old renders.
    return H3_LICENSE.is_file() and H3_LICENSE.stat().st_size > 30


def engines() -> dict:
    return {
        "ltx": {"label": "LTX-2.5 · 22B · Audio", "modes": ["t2v", "i2v"], "presets": W.LTX_PRESETS,
                "seconds": [3, 4, 5, 6, 8, 10], "audio": True, "available": True},
        "wan5": {"label": "Wan 2.2 · 5B · Apache 2.0", "modes": ["t2v", "i2v"], "presets": W.WAN5_PRESETS,
                 "seconds": [3, 4, 5, 6], "audio": False, "available": False,
                 "quality_notice": "Auf diesem MPS-System zeigten echte Tests korrupte Farbmuster trotz korrekter Gewichte/VAE. Vorläufig deaktiviert; kein Qualitätsverlust wird als Erfolg ausgegeben."},
        "wan14": {"label": "Wan 2.2 · A14B Q8 · Detail", "modes": ["t2v", "i2v"], "presets": W.WAN14_PRESETS,
                  "seconds": [3, 4, 5], "audio": False, "available": W.wan14_installed()},
        "h3": {"label": "MiniMax H3 · Zusatzlizenz nötig", "modes": ["t2v", "i2v", "flf2v"],
               "presets": {"master": W.H3_PRESETS["master"]}, "seconds": [5, 8, 10], "audio": True,
               "available": h3_authorized(), "license_notice": H3_NOTICE},
        "h3ref": {"label": "MiniMax H3 Referenz · Zusatzlizenz nötig", "modes": ["r2v"],
                  "presets": {"master": W.H3_PRESETS["master"]}, "seconds": [5, 8, 10], "audio": True,
                  "available": h3_authorized(), "license_notice": H3_NOTICE},
    }


def can_delete(job: dict) -> bool:
    return job["status"] not in ("queued", "running", "cancelling")


def serializable_jobs(jobs) -> list:
    return sorted(({k:v for k,v in j.items() if not k.startswith("_")} for j in jobs), key=lambda j:j["created"])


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
    if engine.startswith("h3") and not h3_authorized():
        raise ValueError(H3_NOTICE)
    if not e["available"]:
        raise ValueError(e.get("quality_notice", "Modelldateien fehlen noch oder der Download ist nicht verifiziert"))
    preset = fields.get("preset") or settings.get(f"{engine}_preset", "max" if engine == "ltx" else "master" if engine.startswith("h3") else "high")
    if preset not in e["presets"]:
        raise ValueError("Ungültiges Qualitätspreset")
    try:
        seconds = float(fields.get("seconds") or settings.get("default_seconds", 5))
        if not math.isfinite(seconds) or seconds not in e["seconds"]:
            raise ValueError()
        count = int(fields.get("count") or 1)
        seed_text = fields.get("seed", "").strip()
        seed = int(seed_text) if seed_text else W.new_seed()
        if not 1 <= count <= 4 or not 0 <= seed <= 2**48 - 4096:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Dauer, Variantenanzahl oder Seed ungültig") from None
    aspect = fields.get("aspect") or settings.get("default_aspect", "16:9")
    if aspect not in ASPECTS or (aspect == "image" and not images):
        raise ValueError("Ungültiges Format; 'wie Bild' braucht ein Eingabebild")
    max_images = 9 if engine == "h3ref" else 2 if engine == "h3" else 1
    if len(images) > max_images:
        raise ValueError(f"Dieses Modell akzeptiert maximal {max_images} Bild(er)")
    if engine == "h3ref" and not images:
        raise ValueError("Referenz-Modus braucht mindestens ein Bild")
    if len(images) == 2 and fields.get("use_last_frame") != "1":
        raise ValueError("Zwei Bilder: Option 'letzter Frame' aktivieren")
    upscale = fields.get("upscale") or settings.get("delivery_upscale", "1080p")
    if upscale not in ("none", "1080p", "4k"):
        raise ValueError("Ungültiges Exportformat")
    return {"prompt": prompt, "engine": engine, "preset": preset, "seconds": seconds, "aspect": aspect,
            "seed": seed, "count": count, "upscale": upscale, "images": images,
            "use_last_frame": fields.get("use_last_frame") == "1",
            "enhance": fields.get("enhance", "1" if settings.get("enhance_prompt", False) else "0") == "1"}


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
    if result["delivery_upscale"] not in ("none", "1080p", "4k"):
        raise ValueError("Exportformat ungültig")
    if result["default_engine"] not in engines():
        raise ValueError("Standardmodell ungültig")
    if result["default_aspect"] not in ASPECTS:
        raise ValueError("Standardformat ungültig")
    if not 0.5 <= float(result["ltx_image_strength"]) <= 1.0:
        raise ValueError("Bildstärke muss zwischen 0.5 und 1.0 liegen")
    for engine in ("ltx", "wan5", "wan14", "h3"):
        key = f"{engine}_preset"
        if key in result and result[key] not in engines()[engine]["presets"]:
            raise ValueError(f"Preset für {engine} ungültig")
    if result["enhancer_model"] != current["enhancer_model"]:
        raise ValueError("Modellwechsel im Prompt-Optimierer ist nicht freigegeben")
    return result
