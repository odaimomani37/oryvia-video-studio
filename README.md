# Oryvia Video Studio

A fully local AI video studio for Apple Silicon — text-to-video and image-to-video with LTX-2.5 and Wan 2.2 on Metal/MPS, wrapped in a small AppKit/WKWebView app with a local FastAPI backend. No cloud render, no per-second API billing, no frames leaving the machine.

Built and maintained by [Odai Momani](https://github.com/oryvia) as the working foundation of the Oryvia video pipeline (ComfyUI orchestration, job snapshots, character references, long-video stitching, upscaling and delivery checks).

> Status: active development. The app is run from a local checkout and is optimised for a single-user Mac Studio (M4 Max, 64 GB). Everything below is what has actually been measured on this machine — including the parts that failed.

## Why it exists

Apple Silicon has no first-class local video-generation stack. CUDA-only nodes, Triton/Sage kernels and "just set highvram" advice break on MPS, and most browser UIs assume a remote GPU. This project fills that gap: a local-only listener, MPS-safe workflows, bounded memory, job snapshots, targeted cancellation, aspect-preserving delivery and a verification trail instead of claims.

## What it does

- T2V and I2V with model-specific presets, native frame grids and honest duration display
- Character reference system and swap path, A/B comparison modal, frame snapshot capture
- Long-video stitching and MPS upscaling workers (tiled VAE, no CUDA assumptions)
- Per-job snapshots of settings, prompt, seed, dimensions and native frame count
- Local gallery, HEIC/HEIF upload (pillow-heif, EXIF normalised), 1080p aspect-preserving delivery
- Hardened localhost binding: Host/Origin/Sec-Fetch-Site guards, HTML-escaped user input, no shell interpolation

## Run

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/python -m backend.server      # http://127.0.0.1:8890
```

Or build the shell app with `.venv/bin/python build_app.py`. On launch the backend starts; ComfyUI starts only for a generation. Closing the window does not cancel renders. A compiled **AppKit/WKWebView shell** is used, not a wholly native SwiftUI editor.

## Requirements

- macOS on Apple Silicon with Metal/MPS, PyTorch 2.13, ComfyUI 0.42 with the native LTX, Wan and H3 nodes
- Model weights are **not** in this repo (licences and size); place them where ComfyUI expects them
- Python 3.12 virtualenv for the app, no CUDA, no Triton, no Sage

## Models and provenance

- **LTX-2.5 22B distilled INT8 convrot**: primary working engine, T2V and I2V, audio. Official two-pass 8+3 schedule, CFG=1, x2 spatial latent upscaler. Maximum preset uses 1664×960 in landscape (base pass 832×480), 24 fps. 1080p/4K delivery is an aspect-preserving Lanczos fit with padding, not native 4K or added generative detail.
- **Wan2.2 TI2V-5B FP16**: installed but **disabled after real T2V and I2V failed visual QA** (colorful corrupt bands, 431s/412s). Official model and VAE SHA256 match; image encode/decode roundtrip reconstructs correctly. Symptom matches open ComfyUI issue #16644 on Apple M4 Max / torch 2.13.0. No random numerical patch or known-bad output passed off as success.
- **Wan2.2 A14B Q8_0**: high/low-noise expert pairs for both T2V and I2V. Apache-2.0 base models, QuantStack GGUF conversions. All four weight downloads are checked against HF LFS SHA256; `wan-download.json` is the receipt. Exposed as unavailable until complete, never silently substituted. Full-precision BF16 pairs are not practical resident working sets with 64 GB; Q8 is a quality-conscious compromise. Original task settings retained: T2V shift 12 / noise boundary 0.875 / high CFG 4, low CFG 3; I2V shift 5 / boundary 0.900 / CFG 3.5. The expert switch is computed from the actual discrete sigma schedule, not blindly 50% of step count.
- **MiniMax H3**: prepared fl2va/ref2va adapters, **disabled** without explicit applicable licensing. The Community License excludes EU/UK/US/South Korea, including local use. Existing model files are not proof of permission. The application does not create license acknowledgements or change geography. Master settings preserve 25/res_multistep/beta, ref size max, no Turbo.
- **LTX dev**: official INT8 dev exists but fresh access returned HTTP 401; no account/license acceptance or alternate mirror bypass attempted. Distilled is explicitly labeled, not passed off as dev.
- **HunyuanVideo 1.5**: considered but not installed as a primary engine due to reported Apple MPS black-frame/INT_MAX issues; this is a compatibility risk, not a claim it never works.
- Seedance 2.5 has no official local weights route found. No Seedance paid generation or side-by-side controlled benchmark was performed.

### Original sources

- https://huggingface.co/Lightricks/LTX-2.5
- https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x
- https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B
- https://huggingface.co/Wan-AI/Wan2.2-T2V-A14B
- https://huggingface.co/QuantStack/Wan2.2-T2V-A14B-GGUF
- https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF
- https://huggingface.co/MiniMaxAI/MiniMax-H3/raw/main/LICENSE
- https://huggingface.co/MiniMaxAI/MiniMax-H3/raw/main/docs/QA-about-License.md
- https://seed.bytedance.com/en/blog/one-take-creation-flexible-referencing-introducing-seedance-2-5
- https://github.com/Comfy-Org/ComfyUI/discussions/15109
- https://github.com/Comfy-Org/ComfyUI/issues/16644

## Persistent settings

`~/Library/Application Support/OryviaVideoStudio/settings.json`

Default: LTX maximum, 5 s, 16:9, 24 fps, image conditioning strength 1, native files preserved, 1080p delivery, prompt enhancer OFF (offline), memory cleanup ON, keep awake ON, mass LLM reloading OFF. Presets are model-specific: adding arbitrary sampling steps to a distilled model is not automatically higher quality.

HEIC/HEIF is locally decoded through pillow-heif, EXIF orientation normalized; a real HEIC upload to PNG 384×224 plus targeted preflight cancellation was verified in `evidence/heif-upload.json`.

UI settings are validated and atomically saved. Each job snapshots settings, prompt, seed, actual dimensions and native frame count. H3 17k+5 and LTX 8k+1 frame grids are respected. Exact requested seconds differ slightly from native stream duration; actual values are displayed/probed, not silently fabricated.

## Hardware behavior

`backend/hardware.py` uses Metal/MPS; BLAS runs with 12 performance-core threads; VAE is spatially/temporally tiled. Only one app job is submitted at a time. Queue-idle checks avoid interrupting other ComfyUI work. Inactive vMLX instances are deep-slept, Ollama weights unloaded. A persistent memory lease retains recovery information. No daemons are killed or globally reconfigured. The optional restore wakes one primary model, not both 22+28 GB models. Loading all of them at once had driven swap to ~59 GB before the test; after cleanup observed GPU reached 100% and swap decreased substantially.

MPS watermark is bounded at 1.1/0.9, not unlimited; safe headroom matters. Highvram, concurrent render, arbitrary CPU overthreading, unsupported CUDA/Sage/Triton kernels and quality-reducing caches are not enabled blindly. ComfyUI is launched offline with only the GGUF custom-node folder whitelisted.

## Privacy and security

- Listener bound to 127.0.0.1; Host/Origin/Sec-Fetch-Site guards prevent common DNS-rebinding and cross-site requests.
- User/API strings are escaped for HTML/attributes. No shell interpolation of user prompts.
- Images stay local. The optional prompt enhancer sends **text only** through a strict Gemini proxy to Google; unchecked by default. No cloud video render and no API billing configured.
- AI-generated outputs are labeled as such. Native files are not deleted by gallery removal. No face replacement/restoration, no beauty filters, no synthetic 60-fps interpolation. Source identity is prompted but cannot be guaranteed.
- Runs persist across UI closure; backend restart adopts known ComfyUI prompt IDs without resubmission. Cancellation is targeted by prompt ID; never use global `/interrupt` for unrelated work.

## Verification

```sh
.venv/bin/python -m unittest discover -s tests -v
node --check web/app.js
.venv/bin/python build_app.py
codesign --verify --deep --strict '/Applications/Oryvia Video Studio.app'
```

Real render receipts live in `render-verification.json`, `verify-*.json`, `evidence/` and the app job database, not in mock test output. `tests/inspect_video.py` fully decodes a real MP4 and creates consecutive-frame sheets; those checks do not prove perfect identity or full-speed motion quality.

Observed LTX I2V test: 73 frames / 3.041667s, 442s render, 1664×960 generated, 1872×1080 aspect-preserving delivery. Natural head turn and smile but visible slight face drift/softening and limited mid-shot motion. All frames decoded and inspected as consecutive sheets.

Observed first T2V test: 73 frames / 24 fps / 3.041667 s, 1664×960 generated, 473 s wall time on this machine, GPU peak 100%. Review: credible skin, mostly stable face/lighting, head turn and eyelid movement; some overly long eye closure and stiff neck detail. No hands in the shot, so hand quality is **not tested**. A narrow portrait test, not proof of Seedance-level general performance.

## Roadmap

- SwiftUI or Qt/QML shell instead of the WKWebView wrapper
- Portable preset format so model-specific settings travel with the workflow
- Streaming job events (SSE) instead of polling
- CI for the non-GPU half of the suite on GitHub Actions macOS runners

## Contributing

Issues and PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Please keep the rule that an unmeasured claim is labelled as one.

## License

MIT for the application code — see [LICENSE](LICENSE). Model weights keep their own licences (Apache-2.0 for Wan base models, LTX-2 community licence, MiniMax H3 community licence).
