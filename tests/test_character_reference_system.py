"""Comprehensive tests for Oryvia Video Studio's Advanced Character Reference & Persistent Character System.

Covers:
1. Portrait Reference analysis & facial identity preservation
2. Multi-Angle 8-View Turnaround Sheet slicing & angle mapping (0°, 45°, 90°, 135°, 180°, 225°, 270°, 315°)
3. Quantitative body proportion analysis (height, shoulder/waist ratio, waist/hip ratio, physique build)
4. Manual angle reordering & correction
5. Three reference modes (Face Only, Body Only, Face + Body)
6. Persistent Character Creator & Storage (creation, persistence across restarts, update, duplicate, delete)
7. Character Identity Lock & reference compilation for generative models (H3 LoRA, H3 Ref, LTX, Wan)
8. HTTP REST API endpoints for Character Library, media streaming, and live analysis
"""
from __future__ import annotations

import asyncio
import io
import json
import shutil
import tempfile
import sys
import unittest
from pathlib import Path
from PIL import Image, ImageDraw

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import characters as C
import policy as P
import workflows as W
import server


def create_synthetic_turnaround_sheet(w: int = 1280, h: int = 960) -> Image.Image:
    """Generate a clean synthetic 2x4 turnaround sheet with 8 distinct figure angles."""
    img = Image.new("RGB", (w, h), color=(250, 250, 250))
    d = ImageDraw.Draw(img)
    cw = w // 4
    rh = h // 2

    angles = [0, 45, 90, 135, 180, 225, 270, 315]
    for idx, angle in enumerate(angles):
        r = idx // 4
        c = idx % 4
        cx = c * cw + cw // 2
        cy = r * rh + rh // 2

        # Draw head
        d.ellipse((cx - 20, cy - 160, cx + 20, cy - 110), fill=(215, 160, 130), outline=(40, 30, 25))
        # Hair
        d.ellipse((cx - 20, cy - 165, cx + 20, cy - 135), fill=(55, 35, 25))
        # Torso
        d.polygon([(cx - 35, cy - 110), (cx + 35, cy - 110), (cx + 25, cy - 10), (cx - 25, cy - 10)], fill=(35, 60, 120))
        # Legs
        d.rectangle((cx - 22, cy - 10, cx - 4, cy + 150), fill=(30, 30, 35))
        d.rectangle((cx + 4, cy - 10, cx + 22, cy + 150), fill=(30, 30, 35))
        # Feet
        d.rectangle((cx - 24, cy + 150, cx - 2, cy + 165), fill=(20, 20, 20))
        d.rectangle((cx + 2, cy + 150, cx + 24, cy + 165), fill=(20, 20, 20))
        # Arms
        d.rectangle((cx - 45, cy - 105, cx - 35, cy), fill=(215, 160, 130))
        d.rectangle((cx + 35, cy - 105, cx + 45, cy), fill=(215, 160, 130))
        # Distinct angle marker
        d.text((cx - 15, cy - 80), f"{angle}°", fill=(255, 255, 255))

    return img


def create_synthetic_portrait(w: int = 512, h: int = 768) -> Image.Image:
    """Generate a clean synthetic high-res portrait."""
    img = Image.new("RGB", (w, h), color=(235, 238, 245))
    d = ImageDraw.Draw(img)
    cx, cy = w // 2, int(h * 0.42)

    # Hair back
    d.ellipse((cx - 130, cy - 180, cx + 130, cy + 120), fill=(45, 30, 20))
    # Face oval
    d.ellipse((cx - 85, cy - 130, cx + 85, cy + 90), fill=(215, 165, 135), outline=(190, 140, 110))
    # Eyes
    d.ellipse((cx - 45, cy - 30, cx - 20, cy - 15), fill=(250, 250, 250))
    d.ellipse((cx - 36, cy - 28, cx - 27, cy - 17), fill=(80, 50, 30))
    d.ellipse((cx + 20, cy - 30, cx + 45, cy - 15), fill=(250, 250, 250))
    d.ellipse((cx + 27, cy - 28, cx + 36, cy - 17), fill=(80, 50, 30))
    # Eyebrows
    d.arc((cx - 50, cy - 45, cx - 15, cy - 30), 180, 360, fill=(45, 30, 20), width=3)
    d.arc((cx + 15, cy - 45, cx + 50, cy - 30), 180, 360, fill=(45, 30, 20), width=3)
    # Nose
    d.line([(cx, cy - 15), (cx + 3, cy + 15), (cx - 5, cy + 20), (cx + 5, cy + 20)], fill=(180, 130, 100), width=2)
    # Lips
    d.ellipse((cx - 25, cy + 35, cx + 25, cy + 50), fill=(185, 80, 80))
    # Shoulders / Clothes
    d.polygon([(cx - 160, h), (cx - 80, cy + 120), (cx + 80, cy + 120), (cx + 160, h)], fill=(30, 50, 100))

    return img


class CharacterReferenceProcessorTests(unittest.TestCase):
    """Test Turnaround Sheet processor, view slicing, angle mapping, and proportion analysis."""

    def test_turnaround_sheet_slicing_8_canonical_views(self):
        sheet = create_synthetic_turnaround_sheet()
        views = C.TurnaroundProcessor.slice_turnaround_sheet(sheet)
        self.assertEqual(len(views), 8)

        expected_angles = [0, 45, 90, 135, 180, 225, 270, 315]
        for idx, expected in enumerate(expected_angles):
            v = views[idx]
            self.assertEqual(v["angle"], expected)
            self.assertIn("image", v)
            self.assertIn("raw_crop", v)
            self.assertEqual(v["image"].size, (512, 896))  # Normalized card size
            self.assertGreater(v["raw_crop"].width, 10)
            self.assertGreater(v["raw_crop"].height, 50)

    def test_manual_angle_reordering_override(self):
        sheet = create_synthetic_turnaround_sheet()
        # Custom angle map: user has views flipped or in different order
        custom_map = [180, 135, 90, 45, 0, 315, 270, 225]
        views = C.TurnaroundProcessor.slice_turnaround_sheet(sheet, angle_map=custom_map)
        self.assertEqual(len(views), 8)
        for idx, expected in enumerate(custom_map):
            self.assertEqual(views[idx]["angle"], expected)

    def test_body_proportion_analysis(self):
        sheet = create_synthetic_turnaround_sheet()
        views = C.TurnaroundProcessor.slice_turnaround_sheet(sheet)
        props = C.TurnaroundProcessor.analyze_body_proportions(views)

        self.assertIn("height_px", props)
        self.assertGreater(props["height_px"], 200)
        self.assertIn("shoulder_to_waist_ratio", props)
        self.assertIn("waist_to_hip_ratio", props)
        self.assertIn("build_physique", props)
        self.assertIn("skin_tone_hex", props)
        self.assertTrue(props["skin_tone_hex"].startswith("#"))
        self.assertEqual(props["views_analyzed"], 8)

    def test_portrait_facial_identity_analysis(self):
        portrait = create_synthetic_portrait()
        fa = C.PortraitAnalyzer.analyze_portrait(portrait)

        self.assertEqual(fa["portrait_width"], 512)
        self.assertEqual(fa["portrait_height"], 768)
        self.assertIn("skin_tone_desc", fa)
        self.assertIn("hair_tone_desc", fa)
        self.assertIn("jawline_structure", fa)
        self.assertIn("identity_lock_hash", fa)
        self.assertIn("pore", fa["skin_texture"])


class PersistentCharacterManagerTests(unittest.TestCase):
    """Test full CRUD, persistence across restarts, and compilation for video models."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="ovs_char_test_"))
        self.mgr = C.CharacterManager(storage_dir=self.test_dir)
        self.portrait = create_synthetic_portrait()
        self.turnaround = create_synthetic_turnaround_sheet()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_create_and_read_character(self):
        char = self.mgr.create_character(
            name="Model 01",
            portrait_file=self.portrait,
            turnaround_file=self.turnaround,
            description="Professional medical presenter",
            settings={"reference_mode": "face_body", "face_strength": 0.96, "body_strength": 0.92}
        )

        self.assertIsNotNone(char["id"])
        self.assertEqual(char["name"], "Model 01")
        self.assertEqual(char["reference_mode"], "face_body")
        self.assertEqual(char["face_strength"], 0.96)
        self.assertEqual(char["body_strength"], 0.92)
        self.assertEqual(len(char["views"]), 8)

        # Check on-disk persistence
        char_folder = self.test_dir / char["id"]
        self.assertTrue((char_folder / "character.json").is_file())
        self.assertTrue((char_folder / "portrait.png").is_file())
        self.assertTrue((char_folder / "turnaround_sheet.png").is_file())
        self.assertTrue((char_folder / "thumb.jpg").is_file())
        self.assertTrue((char_folder / "views/view_000.png").is_file())
        self.assertTrue((char_folder / "views/view_180.png").is_file())

    def test_persistence_across_manager_restarts(self):
        # Create character in first manager instance
        char = self.mgr.create_character(
            name="Restart Test Char",
            portrait_file=self.portrait,
            turnaround_file=self.turnaround,
            settings={"priority": "face"}
        )
        cid = char["id"]

        # Simulate complete app restart: instantiate fresh manager pointing to same storage
        fresh_mgr = C.CharacterManager(storage_dir=self.test_dir)
        chars = fresh_mgr.list_characters()
        self.assertTrue(any(c["id"] == cid for c in chars))

        loaded = fresh_mgr.get_character(cid)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["name"], "Restart Test Char")
        self.assertEqual(loaded["priority"], "face")
        self.assertEqual(len(loaded["views"]), 8)

    def test_update_and_duplicate_character(self):
        char = self.mgr.create_character(
            name="Base Model",
            portrait_file=self.portrait,
            turnaround_file=self.turnaround
        )
        cid = char["id"]

        # Update
        updated = self.mgr.update_character(cid, {
            "name": "Base Model Pro",
            "face_strength": 0.88,
            "reference_mode": "face_only"
        })
        self.assertEqual(updated["name"], "Base Model Pro")
        self.assertEqual(updated["face_strength"], 0.88)
        self.assertEqual(updated["reference_mode"], "face_only")

        # Duplicate
        cloned = self.mgr.duplicate_character(cid, new_name="Base Model Pro Copy")
        self.assertNotEqual(cloned["id"], cid)
        self.assertEqual(cloned["name"], "Base Model Pro Copy")
        self.assertEqual(len(cloned["views"]), 8)
        self.assertTrue(Path(cloned["portrait_path"]).is_file())

    def test_delete_character(self):
        char = self.mgr.create_character(
            name="To Delete",
            portrait_file=self.portrait,
            turnaround_file=self.turnaround
        )
        cid = char["id"]
        self.assertTrue((self.test_dir / cid).is_dir())

        ok = self.mgr.delete_character(cid)
        self.assertTrue(ok)
        self.assertFalse((self.test_dir / cid).is_dir())
        self.assertIsNone(self.mgr.get_character(cid))

    def test_compile_references_for_all_modes(self):
        char = self.mgr.create_character(
            name="Model 01",
            portrait_file=self.portrait,
            turnaround_file=self.turnaround
        )
        cid = char["id"]

        # Mode 1: Face Only
        comp_face = self.mgr.compile_character_references(cid, mode_override="face_only")
        self.assertEqual(comp_face["reference_mode"], "face_only")
        self.assertEqual(len(comp_face["ref_images"]), 1)
        self.assertTrue(comp_face["ref_images"][0].endswith("portrait.png"))

        # Mode 2: Body Only
        comp_body = self.mgr.compile_character_references(cid, mode_override="body_only")
        self.assertEqual(comp_body["reference_mode"], "body_only")
        self.assertEqual(len(comp_body["ref_images"]), 8)
        self.assertTrue(all("view_" in p for p in comp_body["ref_images"]))

        # Mode 3: Face + Body (Combined 9 references for MiniMax H3 / ComfyUI)
        comp_combo = self.mgr.compile_character_references(cid, mode_override="face_body")
        self.assertEqual(comp_combo["reference_mode"], "face_body")
        # 1 portrait + 8 views = 9 references
        self.assertEqual(len(comp_combo["ref_images"]), 9)
        self.assertTrue(comp_combo["ref_images"][0].endswith("portrait.png"))
        self.assertIn("character Model 01", comp_combo["prompt_anchor"])


class PolicyAndWorkflowIntegrationTests(unittest.TestCase):
    """Test character integration into Policy validation and Workflow builders."""

    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="ovs_policy_char_"))
        self.orig_storage = C.CHARACTERS_DIR
        C.CHARACTERS_DIR = self.test_dir
        self.mgr = C.CharacterManager(storage_dir=self.test_dir)
        self.portrait = create_synthetic_portrait()
        self.turnaround = create_synthetic_turnaround_sheet()
        self.char = self.mgr.create_character(
            name="Model 01",
            portrait_file=self.portrait,
            turnaround_file=self.turnaround
        )

    def tearDown(self):
        C.CHARACTERS_DIR = self.orig_storage
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_character_swap_validation_with_saved_character(self):
        # Target video file
        dummy_vid = self.test_dir / "target.mp4"
        dummy_vid.write_bytes(b"dummy mp4 content" * 100)

        fields = {
            "character_id": self.char["id"],
            "model": "h3_v15",
            "quality": "max",
            "face_strength": "0.95",
            "body_strength": "0.90",
            "identity_lock": "1"
        }
        files = {"target_video": str(dummy_vid)}

        cfg = P.validate_character_swap(fields, files)
        self.assertEqual(cfg["character_id"], self.char["id"])
        self.assertEqual(cfg["character_name"], "Model 01")
        self.assertEqual(cfg["face_strength"], 0.95)
        self.assertEqual(cfg["body_strength"], 0.90)
        self.assertTrue(cfg["identity_lock"])
        # Verified: source_image was automatically resolved from saved portrait
        self.assertTrue(Path(cfg["source_image"]).is_file())
        self.assertTrue(cfg["source_image"].endswith("portrait.png"))
        # Verified: 9 reference images populated for H3 LoRA
        self.assertEqual(len(cfg["character_ref_images"]), 9)

    def test_video_generation_with_saved_character_locks_prompt_and_refs(self):
        fields = {
            "prompt": "The character is walking through a modern luxury hotel lobby.",
            "engine": "h3ref",
            "character_id": self.char["id"],
            "preset": "master",
            "seconds": "5"
        }
        # Without manually uploading any images!
        cfg = P.validate_generation(fields, images=[])
        self.assertEqual(cfg["character_id"], self.char["id"])
        self.assertEqual(cfg["character_name"], "Model 01")
        # Verified: reference images automatically injected from character
        self.assertEqual(len(cfg["images"]), 9)
        # Verified: prompt prepended with character identity anchor
        self.assertIn("character Model 01", cfg["prompt"])
        self.assertIn("walking through a modern luxury hotel lobby", cfg["prompt"])

    def test_h3_charswap_workflow_includes_swap_strength_and_9_refs(self):
        ref_names = [f"ref_{i}.png" for i in range(9)]
        wf, meta = W.build_h3_charswap(
            prompt="Replace person with Model 01",
            seconds=5.0,
            preset="v15_master",
            aspect="16:9",
            seed=42,
            ref_images=ref_names,
            swap_strength=0.92
        )

        self.assertIn("unet", wf)
        self.assertIn("lora_swap", wf)
        self.assertEqual(wf["lora_swap"]["inputs"]["strength_model"], 0.92)
        self.assertIn("cond", wf)
        cond_inputs = wf["cond"]["inputs"]
        for i in range(9):
            self.assertIn(f"ref_images.ref_image_{i}", cond_inputs)


class CharacterHTTPAPITests(unittest.IsolatedAsyncioTestCase):
    """Test full HTTP endpoints for Character Library, analysis, and media streaming."""

    async def asyncSetUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ovs_char_http_"))
        self.orig_storage = C.CHARACTERS_DIR
        C.CHARACTERS_DIR = self.tmp
        server.CHAR_MGR = C.CharacterManager(storage_dir=self.tmp)

        app = server.make_app()
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

        # Generate sample images
        self.port_bytes = io.BytesIO()
        create_synthetic_portrait().save(self.port_bytes, format="PNG")
        self.port_data = self.port_bytes.getvalue()

        self.turn_bytes = io.BytesIO()
        create_synthetic_turnaround_sheet().save(self.turn_bytes, format="PNG")
        self.turn_data = self.turn_bytes.getvalue()

    async def asyncTearDown(self):
        await self.client.close()
        C.CHARACTERS_DIR = self.orig_storage
        server.CHAR_MGR = C.CharacterManager(storage_dir=self.orig_storage)
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_character_create_get_and_media_endpoints(self):
        # 1. Create character via POST /api/characters
        fd = aiohttp.FormData()
        fd.add_field("name", "Dr. Elena Vance")
        fd.add_field("description", "Senior Radiology Consultant")
        fd.add_field("reference_mode", "face_body")
        fd.add_field("face_strength", "0.98")
        fd.add_field("body_strength", "0.92")
        fd.add_field("portrait", self.port_data, filename="portrait.png", content_type="image/png")
        fd.add_field("turnaround", self.turn_data, filename="turnaround.png", content_type="image/png")

        res = await self.client.post("/api/characters", data=fd)
        self.assertEqual(res.status, 200)
        char = await res.json()
        cid = char["id"]
        self.assertEqual(char["name"], "Dr. Elena Vance")
        self.assertEqual(len(char["views"]), 8)

        # 2. List characters GET /api/characters
        res_list = await self.client.get("/api/characters")
        self.assertEqual(res_list.status, 200)
        data_list = await res_list.json()
        self.assertTrue(any(c["id"] == cid for c in data_list["characters"]))

        # 3. Get single character GET /api/characters/{id}
        res_get = await self.client.get(f"/api/characters/{cid}")
        self.assertEqual(res_get.status, 200)
        data_get = await res_get.json()
        self.assertEqual(data_get["name"], "Dr. Elena Vance")

        # 4. Stream media: portrait, turnaround, thumb, view
        res_p = await self.client.get(f"/api/characters/{cid}/portrait")
        self.assertEqual(res_p.status, 200)
        self.assertEqual(res_p.content_type, "image/png")

        res_v0 = await self.client.get(f"/api/characters/{cid}/views/0")
        self.assertEqual(res_v0.status, 200)
        self.assertEqual(res_v0.content_type, "image/png")

        # 5. Live Portrait Analysis POST /api/characters/analyze-portrait
        fd_p = aiohttp.FormData()
        fd_p.add_field("portrait", self.port_data, filename="p.png", content_type="image/png")
        res_an_p = await self.client.post("/api/characters/analyze-portrait", data=fd_p)
        self.assertEqual(res_an_p.status, 200)
        an_p = await res_an_p.json()
        self.assertIn("face_analysis", an_p)

        # 6. Live Turnaround Analysis POST /api/characters/analyze-turnaround
        fd_t = aiohttp.FormData()
        fd_t.add_field("turnaround", self.turn_data, filename="t.png", content_type="image/png")
        res_an_t = await self.client.post("/api/characters/analyze-turnaround", data=fd_t)
        self.assertEqual(res_an_t.status, 200)
        an_t = await res_an_t.json()
        self.assertEqual(len(an_t["views"]), 8)
        self.assertTrue(an_t["views"][0]["data_url"].startswith("data:image/png;base64,"))
        self.assertIn("body_analysis", an_t)

        # 7. Update character PUT /api/characters/{id}
        res_up = await self.client.put(f"/api/characters/{cid}", json={"name": "Dr. Vance Chief"})
        self.assertEqual(res_up.status, 200)
        up_data = await res_up.json()
        self.assertEqual(up_data["name"], "Dr. Vance Chief")

        # 8. Duplicate character POST /api/characters/{id}/duplicate
        res_dup = await self.client.post(f"/api/characters/{cid}/duplicate", json={"name": "Dr. Vance Twin"})
        self.assertEqual(res_dup.status, 200)
        dup_data = await res_dup.json()
        self.assertNotEqual(dup_data["id"], cid)
        self.assertEqual(dup_data["name"], "Dr. Vance Twin")

        # 9. Delete character DELETE /api/characters/{id}
        res_del = await self.client.delete(f"/api/characters/{cid}")
        self.assertEqual(res_del.status, 200)
        del_data = await res_del.json()
        self.assertTrue(del_data["ok"])


if __name__ == "__main__":
    unittest.main()
