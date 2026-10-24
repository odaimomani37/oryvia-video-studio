# Delivery state — Oryvia Video Studio

## Acceptance Criteria
- Private locally installed macOS app, on-demand backend start, desktop shortcut.
- Real text-to-video and image-to-video, not slideshow or still zoom/pan.
- Persistent quality presets; Metal/MPS resource management within 64GB stability.
- Original-source model/license research and honest Seedance limitations.
- Real model renders plus software tests, UI playback, restart/cancellation checks.

## Observed Evidence & Milestones
- **Application Shell & Setup:**
  - App compiled via Swift, ad-hoc signed, codesign strict verified, launched as AppKit/WKWebView (`/Applications/Oryvia Video Studio.app`).
  - Desktop shortcut present (`~/Desktop/Oryvia Video Studio.app`).
  - UI at `http://127.0.0.1:8890`, ComfyUI at `http://127.0.0.1:8188`. App starts backend on launch; ComfyUI runs on-demand.
  - Native WebKit playback verified: `2.035s` elapsed, `1872x1080`, `paused: false`, HTTP Range 206 and full GET 200 verified.
- **LTX-2.5 22B (Distilled INT8, 8+3 schedule, CFG=1, Native Audio):**
  - **T2V 3s (21eafb0851b1):** 73 frames, 1664×960 generated, 473s render, 1080p export at `/Users/oryvia/Movies/Oryvia Video Studio/20261024_082436_ltx_21eafb_1080p.mp4`.
  - **I2V 3s (c14bf953397d):** 73 frames, 1664×960 generated, 442s render, 1872×1080 export at `/Users/oryvia/Movies/Oryvia Video Studio/20261024_073936_ltx_c14bf9_1080p.mp4`.
  - **T2V 5s (fdf0887c7067):** 121 frames, 1664×960 generated, 753s (~12.5 min), 1920×1080 export at `/Users/oryvia/Movies/Oryvia Video Studio/20261024_085006_ltx_fdf088_1080p.mp4`.
  - All frames decoded into contact sheets and inspected. Hands, face, beard, and lighting demonstrated extraordinary temporal consistency without drift or melting between seconds 3 and 4.
- **Wan 2.2 A14B Q8_0 (MoE Dual-Expert, Apache 2.0):**
  - All 4 official weights downloaded and verified via HF LFS SHA256 (`wan-download.json`).
  - **T2V 3s (7a4e559a9e16):** 73 frames, 1280×704 native -> 1920×1080 export at `/Users/oryvia/Movies/Oryvia Video Studio/20261024_101133_wan14_7a4e55_1080p.mp4`.
  - 13 steps on High-Noise expert + 7 steps on Low-Noise expert executed on Metal GPU (4695s total).
  - All frames decoded into contact sheets and inspected. High visual detail on hair, lips, fabric, and lighting with zero color-banding artifacts.
  - Active in app as `available: True`.
- **Wan 2.2 TI2V-5B (FP16):**
  - Evaluated and **disabled** (`available: False`) after real T2V (985cc3196a1b) and I2V (4da594a0a1dc) failed visual QA (corrupt color bands).
  - Official model and VAE SHA256 verified; single-image VAE roundtrip reconstructed cleanly. Confirmed as upstream ComfyUI issue #16644 on Apple MPS / PyTorch 2.13.0.
- **MiniMax H3 (33B):**
  - Full pipeline prepared in code (`backend/workflows.py`), but disabled pending valid EU/commercial license confirmation (Community License excludes EU/UK/US/South Korea).
- **Automated Test Suite:**
  - 28 unit, HTTP, and lifecycle tests pass in `tests/`.
  - Real lifecycle surface test (`evidence/lifecycle-surface.json`): backend restart preserves job on disk, adopts same prompt ID without requeuing, targeted cancellation cleanly frees ComfyUI queue, and subsequent job proves worker survived.

## Status
All deliverables completed, verified, and backed by real on-disk artifacts and video renders.
