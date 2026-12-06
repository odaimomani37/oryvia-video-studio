"""ComfyUI API-graph builders for Oryvia Video Studio.

Engines
  ltx   : LTX-2.5 22B distilled (int8) - two-pass (base + x2 latent upscaler), native audio.
          Text->Video and Image->Video (first frame).
  h3    : MiniMax H3 fl2va (Text->Video, first/last-frame Image->Video), native stereo audio.
  h3ref : MiniMax H3 ref2va (reference-to-video: identity / outfit / location references).

All graphs only use nodes verified on this ComfyUI install (object_info, 2026-10-24).
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

LTX_LOCAL_TEMPLATE = Path(__file__).resolve().parent.parent / "workflows/08_LTX_2_5_Video_T2V.json"
LTX_DOCS_TEMPLATE = Path("/Users/oryvia/Documents/comfy/workflows/api/08_LTX_2_5_Video_T2V.json")
LTX_TEMPLATE = LTX_LOCAL_TEMPLATE if LTX_LOCAL_TEMPLATE.is_file() else LTX_DOCS_TEMPLATE

# ---------------------------------------------------------------- models
LTX_UNET = "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors"
H3_FL2VA = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
H3_REF2VA = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
H3_TE = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
H3_VAE = "minimax_h3_video_vae_fp16.safetensors"
H3_AVAE = "minimax_h3_audio_vae_fp32.safetensors"
DMAD_LORA = "dmad_minimax_h3_4step_full_critic_comfyui.safetensors"
REF_TURBO_LORA = "minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors"
H3_CHARSWAP_V15_LORA = "h3_character_swap_v1.5.safetensors"
H3_CHARSWAP_V1_LORA = "h3_character_swap_pro4500_1000.safetensors"

# ---------------------------------------------------------------- presets
# LTX: distilled model -> fixed official sigma schedules; quality scales with resolution.
LTX_PRESETS = {
    "draft":  {"label": "Entwurf · ~960×512", "mp": 0.52},
    "high":   {"label": "Hoch · ~1280×704", "mp": 0.92},
    "max":    {"label": "Maximum · ~1664×960", "mp": 1.55},
}
# H3: master = user's permanent standard (25 steps, res_multistep, beta, no turbo/distill).
H3_PRESETS = {
    "preview": {"label": "Vorschau (DMAD 4 Steps)",  "steps": 4,  "sampler": "lcm",           "scheduler": "simple", "lora": "dmad"},
    "high":    {"label": "Hoch (DMAD 8 Steps)",      "steps": 8,  "sampler": "lcm",           "scheduler": "simple", "lora": "dmad"},
    "master":  {"label": "Master (25 Steps, kein Turbo)", "steps": 25, "sampler": "res_multistep", "scheduler": "beta", "lora": None},
}
# MiniMax H3 Character Swap (akatz-ai LoRA V1.5 & V1)
H3_CHARSWAP_PRESETS = {
    "v15_master": {"label": "Character Swap V1.5 · Master (25 Steps)", "lora": H3_CHARSWAP_V15_LORA, "steps": 25, "sampler": "res_multistep", "scheduler": "beta", "turbo": None},
    "v15_turbo":  {"label": "Character Swap V1.5 · Turbo (8 Steps)",  "lora": H3_CHARSWAP_V15_LORA, "steps": 8,  "sampler": "res_multistep", "scheduler": "beta", "turbo": REF_TURBO_LORA},
    "v1_master":  {"label": "Character Swap V1 · Legacy (25 Steps)",  "lora": H3_CHARSWAP_V1_LORA,  "steps": 25, "sampler": "res_multistep", "scheduler": "beta", "turbo": None},
}


def h3_frames(seconds: float) -> int:
    """Snap to MiniMax H3's 17k+5 frame grid at 24 fps (124=5.2s, 192=8s, 243=10s, 362=15s)."""
    n = max(5, round(seconds * 24))
    return n + (5 - n % 17) % 17


def ltx_frames(seconds: float) -> int:
    return int(round(seconds)) * 24 + 1


def _snap(v: float, m: int) -> int:
    return max(m, int(round(v / m)) * m)


def dims_for(aspect: str, mp: float, multiple: int, image_size: tuple[int, int] | None = None) -> tuple[int, int]:
    """Width/height for target megapixels. aspect 'image' follows the input image."""
    if aspect == "image":
        if not image_size or min(image_size) <= 0:
            raise ValueError("Bildformat benötigt gültige Bildabmessungen")
        ar = image_size[0] / image_size[1]
    else:
        a, b = (aspect or "16:9").split(":")
        ar = float(a) / float(b)
    px = mp * 1_000_000
    w = math.sqrt(px * ar)
    h = w / ar
    return _snap(w, multiple), _snap(h, multiple)


def h3_dims(aspect: str, image_size=None) -> tuple[int, int]:
    """H3 native canvas: 768 px short edge, max 768x1344, multiples of 32."""
    if aspect == "image":
        if not image_size or min(image_size) <= 0:
            raise ValueError("Bildformat benötigt gültige Bildabmessungen")
        ar = image_size[0] / image_size[1]
    else:
        a, b = (aspect or "16:9").split(":")
        ar = float(a) / float(b)
    if ar >= 1:
        h = 768
        w = min(1344, _snap(768 * ar, 32))
    else:
        w = 768
        h = min(1344, _snap(768 / ar, 32))
    return w, h


# ====================================================================== LTX-2.5
def build_ltx(prompt: str, *, seconds: int, preset: str, aspect: str, seed: int,
              image_name: str | None = None, image_size=None, image_strength: float = 0.9,
              prefix: str = "OVS/ltx", quality_mode: str | None = None) -> tuple[dict, dict]:
    p = json.loads(LTX_TEMPLATE.read_text())["data"]["prompt"]
    mp = LTX_PRESETS[preset]["mp"]
    if quality_mode == "720p" and mp > 0.92:
        mp = 0.92
    elif quality_mode == "4k_native" and seconds <= 6:
        mp = max(mp, 2.07)
    # final dims must be divisible by 64 (base pass = half size, latent stride 32)
    w, h = dims_for(aspect, mp, 64, image_size)
    p["405:372"]["inputs"]["value"] = w
    p["405:360"]["inputs"]["value"] = h
    p.pop("409", None)
    p["405:362"]["inputs"]["value"] = int(seconds)
    p["405:376"]["inputs"]["value"] = prompt
    # Remove the unused optional prompt-expander branch entirely. No network calls.
    p["405:364"]["inputs"]["text"] = ["405:376", 0]
    for unused in ("405:380", "405:381", "405:382", "405:383", "405:393"):
        p.pop(unused, None)
    p["405:339"]["inputs"]["noise_seed"] = seed
    p["405:338"]["inputs"]["noise_seed"] = (seed * 7 + 13) % (2**48)
    p["75"]["inputs"]["filename_prefix"] = prefix

    if image_name:
        # official LTX-2.5 I2V wiring (comfy template video_ltx2_5_i2v):
        # LoadImage -> resize longer edge 1536 lanczos -> LTXVPreprocess(18)
        # -> ImgToVideoInplace on base latent and again (1.0) after the x2 latent upsampler
        p["ovs_img"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
        p["ovs_resize"] = {"class_type": "ResizeImageMaskNode", "inputs": {
            "input": ["ovs_img", 0], "resize_type": "scale longer dimension",
            "resize_type.longer_size": 1536, "scale_method": "lanczos"}}
        p["ovs_pre"] = {"class_type": "LTXVPreprocess", "inputs": {"image": ["ovs_resize", 0], "img_compression": 18}}
        p["ovs_i2v_base"] = {"class_type": "LTXVImgToVideoInplace", "inputs": {
            "vae": ["405:385", 0], "image": ["ovs_pre", 0], "latent": ["405:356", 0],
            "strength": float(image_strength), "bypass": False}}
        p["ovs_i2v_up"] = {"class_type": "LTXVImgToVideoInplace", "inputs": {
            "vae": ["405:385", 0], "image": ["ovs_pre", 0], "latent": ["405:348", 0],
            "strength": 1.0, "bypass": False}}
        p["405:377"]["inputs"]["video_latent"] = ["ovs_i2v_base", 0]
        p["405:340"]["inputs"]["video_latent"] = ["ovs_i2v_up", 0]

    meta = {"engine": "ltx", "width": w, "height": h, "frames": ltx_frames(seconds), "fps": 24,
            "steps": "8 + 3 (distilled, x2 latent upscale)", "base": f"{w//2}x{h//2}"}
    return p, meta


# ====================================================================== MiniMax H3
def _h3_common(wf: dict, model_name: str, preset: str, lora_override: str | None = None, use_h3_opt: bool = True) -> str:
    cfg = H3_PRESETS[preset]
    wf["unet"] = {"class_type": "UNETLoader", "inputs": {"unet_name": model_name, "weight_dtype": "default"}}
    last = "unet"
    lora = lora_override if cfg["lora"] else None
    if lora:
        wf["lora"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": [last, 0], "lora_name": lora, "strength_model": 1.0}}
        last = "lora"
        if lora == DMAD_LORA:
            wf["shift"] = {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": [last, 0], "shift_video": 12.0, "shift_audio": 2.0}}
            last = "shift"
    wf["attn"] = {"class_type": "ModelAttentionBackend", "inputs": {"model": [last, 0], "attention": "pytorch attention"}}
    last = "attn"
    if use_h3_opt:
        wf["mem_opt"] = {
            "class_type": "H3MemoryOptimization",
            "inputs": {
                "model": [last, 0],
                "fused_qkv": "auto",
                "mlp_memory": "auto",
                "chunk_rows": 4096,
                "preserve_precision": True,
                "precision_mode": "Auto",
                "qkv_streaming_mode": "Auto",
                "embedding_memory_mode": "Auto",
                "kitchen_v_memory_mode": "Standard",
            },
        }
        last = "mem_opt"
    wf["clip"] = {"class_type": "CLIPLoader", "inputs": {"clip_name": H3_TE, "type": "minimax", "device": "default"}}
    wf["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": H3_VAE}}
    wf["avae"] = {"class_type": "VAELoader", "inputs": {"vae_name": H3_AVAE}}
    return last


def _h3_tail(wf: dict, model_node: str, cond_node: str, preset: str, seed: int, prefix: str):
    cfg = H3_PRESETS[preset]
    wf["guider"] = {"class_type": "BasicGuider", "inputs": {"model": [model_node, 0], "conditioning": [cond_node, 0]}}
    wf["noise"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}}
    wf["sampler"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": cfg["sampler"]}}
    wf["sched"] = {"class_type": "BasicScheduler", "inputs": {"model": [model_node, 0], "scheduler": cfg["scheduler"], "steps": cfg["steps"], "denoise": 1.0}}
    wf["sample"] = {"class_type": "SamplerCustomAdvanced", "inputs": {
        "noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler", 0],
        "sigmas": ["sched", 0], "latent_image": [cond_node, 1]}}
    wf["dec_v"] = {"class_type": "VAEDecodeTiled", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0],
        "tile_size": 512, "overlap": 64, "temporal_size": 64, "temporal_overlap": 16}}
    wf["dec_a"] = {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["sample", 0], "vae": ["avae", 0]}}
    wf["mkvid"] = {"class_type": "CreateVideo", "inputs": {"images": ["dec_v", 0], "audio": ["dec_a", 0], "fps": 24.0}}
    wf["save"] = {"class_type": "SaveVideo", "inputs": {"video": ["mkvid", 0], "filename_prefix": prefix,
                                                         "format": "auto", "format.codec": "auto"}}


def build_h3(prompt: str, *, seconds: float, preset: str, aspect: str, seed: int,
             first_frame: str | None = None, last_frame: str | None = None, image_size=None,
             prefix: str = "OVS/h3") -> tuple[dict, dict]:
    wf: dict = {}
    model = _h3_common(wf, H3_FL2VA, preset, DMAD_LORA)
    w, h = h3_dims(aspect, image_size)
    frames = h3_frames(seconds)
    inputs = {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": prompt, "width": w, "height": h, "length": frames}
    if first_frame:
        wf["img_first"] = {"class_type": "LoadImage", "inputs": {"image": first_frame}}
        inputs["first_frame"] = ["img_first", 0]
    if last_frame:
        wf["img_last"] = {"class_type": "LoadImage", "inputs": {"image": last_frame}}
        inputs["last_frame"] = ["img_last", 0]
    wf["cond"] = {"class_type": "MiniMaxH3ImageToVideo", "inputs": inputs}
    _h3_tail(wf, model, "cond", preset, seed, prefix)
    cfg = H3_PRESETS[preset]
    meta = {"engine": "h3", "width": w, "height": h, "frames": frames, "fps": 24,
            "steps": f'{cfg["steps"]} ({cfg["sampler"]}/{cfg["scheduler"]}{", DMAD" if cfg["lora"] else ", no turbo"})'}
    return wf, meta


def build_h3_ref(prompt: str, *, seconds: float, preset: str, aspect: str, seed: int,
                 ref_images: list[str], image_size=None, prefix: str = "OVS/h3ref") -> tuple[dict, dict]:
    wf: dict = {}
    model = _h3_common(wf, H3_REF2VA, preset, REF_TURBO_LORA)
    w, h = h3_dims(aspect, image_size)
    frames = h3_frames(seconds)
    inputs = {"clip": ["clip", 0], "vae": ["vae", 0], "audio_vae": ["avae", 0], "prompt": prompt,
              "width": w, "height": h, "length": frames,
              "ref_image_size": "max" if preset == "master" else "match"}
    for i, name in enumerate(ref_images[:9]):
        wf[f"ref{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        inputs[f"ref_images.ref_image_{i}"] = [f"ref{i}", 0]
    wf["cond"] = {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": inputs}
    _h3_tail(wf, model, "cond", preset, seed, prefix)
    if H3_PRESETS[preset]["lora"]:
        wf["sampler"]["inputs"]["sampler_name"] = "res_multistep"
        wf["sched"]["inputs"]["steps"] = 8 if preset == "high" else 4
    meta = {"engine": "h3ref", "width": w, "height": h, "frames": frames, "fps": 24,
            "ref_image_size": inputs["ref_image_size"], "steps": wf["sched"]["inputs"]["steps"]}
    return wf, meta


def h3_charswap_installed() -> bool:
    base = Path("/Users/oryvia/ComfyUI/models/loras/MiniMaxH3")
    return (base / H3_CHARSWAP_V15_LORA).is_file()


def build_h3_charswap(prompt: str, *, seconds: float, preset: str, aspect: str, seed: int,
                      ref_images: list[str], image_size=None, prefix: str = "OVS/h3swap",
                      swap_strength: float = 1.0) -> tuple[dict, dict]:
    """MiniMax H3 Character Swap (akatz-ai LoRA V1.5 / V1).
    
    Replaces a person in source footage/image with target character identity,
    preserving motion, facial expressions, physics, clothing, and audio.
    """
    wf: dict = {}
    cfg = H3_CHARSWAP_PRESETS[preset]
    wf["unet"] = {"class_type": "UNETLoader", "inputs": {"unet_name": H3_REF2VA, "weight_dtype": "default"}}
    last = "unet"
    if cfg.get("turbo"):
        wf["lora_turbo"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": [last, 0], "lora_name": cfg["turbo"], "strength_model": 1.0}}
        last = "lora_turbo"
    wf["lora_swap"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": [last, 0], "lora_name": cfg["lora"], "strength_model": float(swap_strength)}}
    last = "lora_swap"
    wf["attn"] = {"class_type": "ModelAttentionBackend", "inputs": {"model": [last, 0], "attention": "pytorch attention"}}
    last = "attn"
    wf["mem_opt"] = {
        "class_type": "H3MemoryOptimization",
        "inputs": {
            "model": [last, 0],
            "fused_qkv": "auto",
            "mlp_memory": "auto",
            "chunk_rows": 4096,
            "preserve_precision": True,
            "precision_mode": "Auto",
            "qkv_streaming_mode": "Auto",
            "embedding_memory_mode": "Auto",
            "kitchen_v_memory_mode": "Standard",
        },
    }
    last = "mem_opt"
    wf["clip"] = {"class_type": "CLIPLoader", "inputs": {"clip_name": H3_TE, "type": "minimax", "device": "default"}}
    wf["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": H3_VAE}}
    wf["avae"] = {"class_type": "VAELoader", "inputs": {"vae_name": H3_AVAE}}

    w, h = h3_dims(aspect, image_size)
    frames = h3_frames(seconds)
    inputs = {
        "clip": ["clip", 0], "vae": ["vae", 0], "audio_vae": ["avae", 0], "prompt": prompt,
        "width": w, "height": h, "length": frames,
        "ref_image_size": "max" if "master" in preset else "match"
    }
    for i, name in enumerate(ref_images[:9]):
        wf[f"ref{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        inputs[f"ref_images.ref_image_{i}"] = [f"ref{i}", 0]
    wf["cond"] = {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": inputs}
    _h3_tail(wf, last, "cond", "master", seed, prefix)
    wf["sampler"]["inputs"]["sampler_name"] = cfg["sampler"]
    wf["sched"]["inputs"]["scheduler"] = cfg["scheduler"]
    wf["sched"]["inputs"]["steps"] = cfg["steps"]
    meta = {
        "engine": "h3charswap", "width": w, "height": h, "frames": frames, "fps": 24,
        "lora": cfg["lora"], "steps": cfg["steps"], "sampler": cfg["sampler"], "scheduler": cfg["scheduler"]
    }
    return wf, meta


# ====================================================================== Wan 2.2
WAN5_PRESETS = {
    "draft": {"label": "Entwurf · 480p · 20 Steps", "mp": 0.4, "steps": 20},
    "high": {"label": "Hoch · 720p · 30 Steps", "mp": 0.9, "steps": 30},
}
WAN14_PRESETS = {
    "draft": {"label": "Entwurf · 480p · 20 Steps", "mp": 0.4, "steps": 20},
    "high": {"label": "Hoch · 720p · 30 Steps", "mp": 0.9, "steps": 30},
    "max": {"label": "Maximum · 720p · 40 Steps", "mp": 0.9, "steps": 40},
}
WAN_NEGATIVE = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，"
    "最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，"
    "畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，倒着走"
)


def wan14_installed() -> bool:
    manifest = Path(__file__).resolve().parent.parent / "wan-download.json"
    if not manifest.is_file():
        return False
    try:
        m = json.loads(manifest.read_text())
        base = Path.home() / "ComfyUI/models/unet"
        return (m["status"] == "complete" and len(m["files"]) == 4 and
                all(f["verified"] and (base / f["name"]).is_file() and
                    (base / f["name"]).stat().st_size == f["size"] for f in m["files"]))
    except (OSError, ValueError, KeyError):
        return False


def _wan_io(wf: dict, prompt: str, vae_name: str):
    wf["clip"] = {"class_type": "CLIPLoader", "inputs": {
        "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}}
    wf["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}}
    wf["pos"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}}
    wf["neg"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": WAN_NEGATIVE}}


def _wan_save(wf: dict, sample: str, prefix: str):
    wf["decode"] = {"class_type": "VAEDecodeTiled", "inputs": {"samples": [sample, 0], "vae": ["vae", 0],
        "tile_size": 512, "overlap": 64, "temporal_size": 64, "temporal_overlap": 16}}
    wf["create"] = {"class_type": "CreateVideo", "inputs": {"images": ["decode", 0], "fps": 24.0}}
    wf["save"] = {"class_type": "SaveVideo", "inputs": {"video": ["create", 0], "filename_prefix": prefix,
        "format": "auto", "format.codec": "auto"}}


def build_wan5(prompt: str, *, seconds: float, preset: str, aspect: str, seed: int,
               image_name: str | None = None, image_size=None, prefix="OVS/wan5") -> tuple[dict, dict]:
    cfg = WAN5_PRESETS[preset]
    w, h = dims_for(aspect, cfg["mp"], 64, image_size)
    frames = int(seconds * 24) + 1
    wf = {}
    _wan_io(wf, prompt, "wan2.2_vae.safetensors")
    wf["unet"] = {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_ti2v_5B_fp16.safetensors", "weight_dtype": "default"}}
    wf["shift"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": ["unet", 0], "shift": 8.0}}
    wf["latent"] = {"class_type": "Wan22ImageToVideoLatent", "inputs": {"vae": ["vae", 0],
        "width": w, "height": h, "length": frames, "batch_size": 1}}
    if image_name:
        wf["image"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
        wf["latent"]["inputs"]["start_image"] = ["image", 0]
    wf["sample"] = {"class_type": "KSampler", "inputs": {"model": ["shift", 0], "positive": ["pos", 0],
        "negative": ["neg", 0], "latent_image": ["latent", 0], "seed": seed, "steps": cfg["steps"], "cfg": 5.0,
        "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}}
    _wan_save(wf, "sample", prefix)
    return wf, {"engine": "wan5", "width": w, "height": h, "frames": frames, "fps": 24, "steps": cfg["steps"], "audio": False}


def build_wan14(prompt: str, *, seconds: float, preset: str, aspect: str, seed: int,
                image_name: str | None = None, image_size=None, prefix="OVS/wan14") -> tuple[dict, dict]:
    cfg = WAN14_PRESETS[preset]
    w, h = dims_for(aspect, cfg["mp"], 32, image_size)
    frames = int(seconds * 24) + 1
    wf = {}
    _wan_io(wf, prompt, "wan_2.1_vae.safetensors")
    mode = "I2V" if image_name else "T2V"
    # Original Wan2.2 task configs; threshold is a noise timestep, NOT half the steps.
    shift = 5.0 if image_name else 12.0
    noise_boundary = 0.900 if image_name else 0.875
    high_cfg, low_cfg = (3.5, 3.5) if image_name else (4.0, 3.0)
    for part, label in (("high", "HighNoise"), ("low", "LowNoise")):
        wf[f"unet_{part}"] = {"class_type": "UnetLoaderGGUF", "inputs": {
            "unet_name": f"Wan2.2-{mode}-A14B-{label}-Q8_0.gguf"}}
        wf[f"shift_{part}"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": [f"unet_{part}", 0], "shift": shift}}
    pos, neg = ["pos", 0], ["neg", 0]
    if image_name:
        wf["image"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
        wf["latent"] = {"class_type": "WanImageToVideo", "inputs": {"positive": pos, "negative": neg,
            "vae": ["vae", 0], "width": w, "height": h, "length": frames, "batch_size": 1, "start_image": ["image", 0]}}
        pos, neg, latent = ["latent", 0], ["latent", 1], ["latent", 2]
    else:
        wf["latent"] = {"class_type": "EmptyHunyuanLatentVideo", "inputs": {
            "width": w, "height": h, "length": frames, "batch_size": 1}}
        latent = ["latent", 0]
    steps = cfg["steps"]
    # Match Comfy's simple_scheduler discretisation (1000-point ModelSamplingDiscreteFlow).
    boundary = sum(1 for index in range(steps)
                   if shift * (1 - int(index * 1000 / steps) / 1000) /
                      (1 + (shift - 1) * (1 - int(index * 1000 / steps) / 1000)) >= noise_boundary)
    boundary = max(1, min(steps - 1, boundary))
    for part, start, end, add, leftover in (("high", 0, boundary, "enable", "enable"), ("low", boundary, steps, "disable", "disable")):
        wf[f"sample_{part}"] = {"class_type": "KSamplerAdvanced", "inputs": {
            "model": [f"shift_{part}", 0], "positive": pos, "negative": neg,
            "latent_image": latent if part == "high" else ["sample_high", 0],
            "add_noise": add, "noise_seed": seed, "steps": steps, "cfg": high_cfg if part == "high" else low_cfg,
            "sampler_name": "euler", "scheduler": "simple", "start_at_step": start,
            "end_at_step": end, "return_with_leftover_noise": leftover}}
    _wan_save(wf, "sample_low", prefix)
    return wf, {"engine": "wan14", "width": w, "height": h, "frames": frames, "fps": 24,
                "steps": steps, "quantization": "Q8_0", "audio": False, "shift": shift,
                "noise_boundary": noise_boundary, "expert_switch_step": boundary, "guidance": [high_cfg, low_cfg]}


def new_seed() -> int:
    return random.randint(1, 2**31 - 1)
