"""Storyboard planning and narrative progression for Oryvia Video Studio.

Deconstructs long video prompts (up to 30 minutes / 1800 seconds) into sequential,
coherent scenes that maintain character identity, clothing, lighting, and setting
while progressing the narrative naturally across cuts.
"""
from __future__ import annotations

import json
import math
import os
import re
from typing import Any


def plan_scene_durations(total_seconds: float, default_clip: float = 5.0) -> list[float]:
    """Calculate scene durations that sum exactly to total_seconds.
    
    Keeps each clip in the optimal single-shot diffusion range (3.0s to 7.5s).
    """
    total = round(float(total_seconds), 2)
    if total <= 10.0:
        return [total]
    
    num_scenes = max(2, int(round(total / default_clip)))
    base = round(total / num_scenes, 2)
    durations = [base] * num_scenes
    
    # Adjust slight floating point remainder on the final scene
    remainder = round(total - sum(durations), 2)
    durations[-1] = round(durations[-1] + remainder, 2)
    
    # Sanity check: ensure last scene is not too short (< 2.5s)
    if len(durations) > 1 and durations[-1] < 2.5:
        borrow = round(3.0 - durations[-1], 2)
        durations[-2] = round(durations[-2] - borrow, 2)
        durations[-1] = 3.0
        
    return durations


CAMERA_PERSPECTIVES = [
    "medium shot, camera tracks smoothly alongside the subject",
    "close medium perspective, steady cinematic tracking with natural depth of field",
    "subtle camera push-in, capturing fine facial micro-expressions and motivated light",
    "dynamic side tracking angle, fluid organic movement with natural motion blur",
    "slight low-angle shot, highlighting subject posture and environment atmosphere",
    "over-the-shoulder perspective, smooth follow motion through the setting",
    "wide environmental shot, showcasing subject interaction within the space",
    "gentle panning motion, reframing the subject smoothly as the action unfolds",
]

NARRATIVE_STAGES = [
    ("Opening & Establishing", "initiating the sequence with calm, focused movement"),
    ("Action Unfolding", "continuing the motion naturally as the subject engages with the surroundings"),
    ("Moment of Focus", "brief subtle pause or shift in attention, natural breathing and eye movement"),
    ("Progressive Motion", "advancing through the scene with organic body mechanics and steady pace"),
    ("Interactive Detail", "focused gesture or interaction, nuanced facial expression"),
    ("Narrative Continuation", "seamless flow into the next space or phase of action"),
    ("Climactic Progression", "dynamic continuation with purposeful, confident movement"),
    ("Resolution & Flow", "settling into the concluding stance with natural momentum"),
]


def extract_core_subject(prompt: str) -> tuple[str, str]:
    """Extract primary subject description and core setting from a prompt."""
    cleaned = prompt.strip()
    sentences = [s.strip() for s in re.split(r"[.!?]+", cleaned) if s.strip()]
    if not sentences:
        return cleaned, "consistent cinematic environment"
    subject = sentences[0]
    setting = sentences[1] if len(sentences) > 1 else "the same environment"
    return subject, setting


def generate_deterministic_storyboard(
    prompt: str,
    total_seconds: float,
    default_clip: float = 5.0,
    has_image: bool = False
) -> list[dict[str, Any]]:
    """Build a deterministic, progressive storyboard when local LLM is asleep or offline."""
    durations = plan_scene_durations(total_seconds, default_clip)
    total_scenes = len(durations)
    
    if total_scenes == 1:
        return [{
            "scene": 1,
            "duration": durations[0],
            "title": "Single Continuous Take",
            "prompt": prompt,
            "camera": "organic cinematic camera movement",
            "status": "pending",
            "clip_path": None,
            "last_frame_path": None,
            "attempts": 0,
            "error": None,
        }]

    # Check if prompt already contains explicit [Scene X] / [Shot X] blocks
    explicit_blocks = re.split(r"(?=\[(?:Scene|Shot|Szene)\s*\d+\])", prompt.strip(), flags=re.IGNORECASE)
    explicit_blocks = [b.strip() for b in explicit_blocks if b.strip() and re.match(r"^\[(?:Scene|Shot|Szene)\s*\d+\]", b.strip(), flags=re.IGNORECASE)]
    if len(explicit_blocks) >= total_scenes:
        scenes_explicit: list[dict[str, Any]] = []
        for i, dur in enumerate(durations):
            idx = i + 1
            block = re.sub(r"^\[(?:Scene|Shot|Szene)\s*\d+\]\s*", "", explicit_blocks[i], flags=re.IGNORECASE).strip()
            cam = CAMERA_PERSPECTIVES[i % len(CAMERA_PERSPECTIVES)]
            scenes_explicit.append({
                "scene": idx,
                "duration": dur,
                "title": f"Szene {idx}/{total_scenes}",
                "prompt": block,
                "camera": cam,
                "status": "pending",
                "clip_path": None,
                "last_frame_path": None,
                "attempts": 0,
                "error": None,
            })
        return scenes_explicit

    core_subject, setting = extract_core_subject(prompt)
    scenes: list[dict[str, Any]] = []
    
    for i, dur in enumerate(durations):
        idx = i + 1
        cam = CAMERA_PERSPECTIVES[i % len(CAMERA_PERSPECTIVES)]
        stage_name, stage_desc = NARRATIVE_STAGES[min(i, len(NARRATIVE_STAGES) - 1)]
        
        if idx == 1:
            scene_prompt = (
                f"{prompt}. Scene 1 of {total_scenes}: {cam}. "
                f"Establishing shot, natural lighting with authentic skin texture and micro-movements."
            )
            title = f"Szene 1/{total_scenes}: Auftakt & Etablierung"
        else:
            # Continuation prompt with identity anchor & last-frame continuity marker
            scene_prompt = (
                f"Continuing seamlessly from the previous frame: {core_subject}. "
                f"Scene {idx} of {total_scenes}: {stage_desc}. {cam}. "
                f"Preserve exact character appearance, facial geometry, clothing and environment lighting without drift. "
                f"Natural breathing, irregular blinking, continuous motion."
            )
            title = f"Szene {idx}/{total_scenes}: Fortführung & Dynamik"
            
        scenes.append({
            "scene": idx,
            "duration": dur,
            "title": title,
            "prompt": scene_prompt,
            "camera": cam,
            "status": "pending",
            "clip_path": None,
            "last_frame_path": None,
            "attempts": 0,
            "error": None,
        })
        
    return scenes


async def generate_llm_storyboard(
    session: Any,
    prompt: str,
    total_seconds: float,
    engine: str,
    default_clip: float = 5.0,
    has_image: bool = False,
    enhancer_url: str = "http://127.0.0.1:8094/v1/chat/completions",
    enhancer_model: str = "qwen3.8-27b-uncensored-8bit"
) -> list[dict[str, Any]]:
    """Use the local uncensored Qwen model to break a prompt into a rich, structured storyboard."""
    durations = plan_scene_durations(total_seconds, default_clip)
    total_scenes = len(durations)
    
    if total_scenes == 1:
        return generate_deterministic_storyboard(prompt, total_seconds, default_clip, has_image)
    
    system_msg = (
        "You are an expert cinematic storyboard director for AI video diffusion. "
        "You break down a video idea into sequential continuous shots. "
        "CRITICAL RULES:\n"
        "1. Every single shot must maintain 100% identical character identity, facial features, hair, clothing, and setting.\n"
        "2. Action flows forward chronologically from shot to shot without looping or jumping back.\n"
        "3. Describe motivated camera moves and realistic lighting.\n"
        "4. Output MUST be valid JSON only (no markdown code blocks, no text outside JSON) in this schema:\n"
        '[{"scene": 1, "title": "...", "prompt": "...", "camera": "..."}, ...]\n'
        f"You must produce exactly {total_scenes} scenes."
    )
    
    user_msg = (
        f"Original Video Prompt: {prompt}\n"
        f"Total Duration: {total_seconds} seconds ({total_scenes} sequential scenes).\n"
        f"Scene durations: {durations}\n"
        "Create the progressive storyboard JSON array now."
    )
    
    try:
        from hardware import request as http_json
        body = {
            "model": enhancer_model,
            "temperature": 0.6,
            "max_tokens": 4096,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg}
            ]
        }
        status, resp = await http_json(session, "POST", enhancer_url, json=body)
        if status == 200 and isinstance(resp, dict):
            raw = resp.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
            if "<think>" in raw:
                raw = raw.split("</think>")[-1].strip()
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
            data = json.loads(raw)
            if isinstance(data, list) and len(data) == total_scenes:
                scenes = []
                for i, item in enumerate(data):
                    idx = i + 1
                    scenes.append({
                        "scene": idx,
                        "duration": durations[i],
                        "title": item.get("title", f"Szene {idx}/{total_scenes}"),
                        "prompt": item.get("prompt", prompt),
                        "camera": item.get("camera", "cinematic camera move"),
                        "status": "pending",
                        "clip_path": None,
                        "last_frame_path": None,
                        "attempts": 0,
                        "error": None,
                    })
                return scenes
    except Exception:
        pass
        
    # Fallback to deterministic generator
    return generate_deterministic_storyboard(prompt, total_seconds, default_clip, has_image)
