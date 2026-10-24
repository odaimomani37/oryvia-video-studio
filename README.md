# Oryvia Video Studio

Private local AI video application for Odai's Mac Studio M4 Max / 64 GB.

## Open

- `/Applications/Oryvia Video Studio.app`
- Desktop shortcut: `~/Desktop/Oryvia Video Studio.app`
- Local UI: http://127.0.0.1:8890
- A compiled **AppKit/WKWebView shell**, not a wholly native SwiftUI editor. The UI and inference run locally. The shell starts the lightweight backend on launch; ComfyUI starts only for a generation. Closing the window does not cancel renders. No LaunchAgent activation was possible in the supervised environment; no reboot-time auto-launch is claimed.

## Models and provenance

- **LTX-2.5 22B distilled INT8 convrot**: primary working engine, T2V and I2V, audio. Official two-pass 8+3 schedule, CFG=1, x2 spatial latent upscaler. Maximum preset uses 1664×960 in landscape (base pass 832×480), 24 fps. 1080p/4K delivery is an aspect-preserving Lanczos fit with padding, not native 4K or added generative detail.
- **Wan2.2 TI2V-5B FP16**: installed but **disabled after real T2V and I2V failed visual QA** (colorful corrupt bands, 431s/412s). Official model and VAE SHA256 match; image encode/decode roundtrip reconstructs correctly. Symptom matches open ComfyUI issue #16644 on Apple M4 Max / torch 2.13.0. No random numerical patch or known-bad output passed off as success.
- **Wan2.2 A14B Q8_0**: high/low-noise expert pairs for both T2V and I2V. Apache-2.0 base models, QuantStack GGUF conversions. All four weight downloads are checked against HF LFS SHA256; `wan-download.json` is the receipt. Exposed as unavailable until complete, never silently substituted. Full-precision BF16 pairs are not practical resident working sets with 64 GB; Q8 is a quality-conscious compromise. Original task settings retained: T2V shift 12 / noise boundary 0.875 / high CFG 4, low CFG 3; I2V shift 5 / boundary 0.900 / CFG 3.5. The expert switch is computed from the actual discrete sigma schedule, not blindly 50% of step count.
- **MiniMax H3**: prepared fl2va/ref2va adapters, **disabled** without explicit applicable licensing. The Community License excludes EU/UK/US/South Korea, including local use. Existing model files are not proof of permission. The application does not create license acknowledgements or change geography. Master settings preserve 25/res_multistep/beta, ref size max, no Turbo. No current H3 render was performed for this delivery.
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

HEIC/HEIF is locally decoded through pillow-heif, EXIF orientation normalized; a real HEIC upload to PNG 384×224 plus targeted preflight cancellation was verified in evidence/heif-upload.json.

UI settings are validated and atomically saved. Each job snapshots settings, prompt, seed, actual dimensions and native frame count. H3 17k+5 and LTX 8k+1 frame grids are respected. Exact requested seconds differ slightly from native stream duration; actual values are displayed/probed, not silently fabricated.

## Hardware behavior

`backend/hardware.py` uses Metal/MPS; BLAS runs with 12 performance-core threads; VAE is spatially/temporally tiled. Only one app job is submitted at a time. Queue-idle checks avoid interrupting other ComfyUI work. Inactive vMLX instances at :8092/:8094 are deep-slept, Ollama weights unloaded. A persistent memory lease retains recovery information. No daemons are killed or globally reconfigured. The optional restore wakes one primary model, not both 22+28 GB models. Loading all of them at once had driven swap to ~59 GB before the test; after cleanup observed GPU reached 100% and swap decreased substantially. Historical swap occupancy is not itself active swap throughput.

MPS watermark is bounded at 1.1/0.9, not unlimited; safe headroom matters. Highvram, concurrent render, arbitrary CPU overthreading, unsupported CUDA/Sage/Triton kernels and quality-reducing caches are not enabled blindly. ComfyUI is launched offline with only the GGUF custom-node folder whitelisted. Native LTX, Wan and H3 nodes come from installed ComfyUI 0.42.0 / PyTorch 2.13.0.

## Privacy and security

- Listener bound to 127.0.0.1; Host/Origin/Sec-Fetch-Site guards prevent common DNS-rebinding and cross-site requests.
- User/API strings are escaped for HTML/attributes. No shell interpolation of user prompts.
- Images stay local. Optional prompt enhancer sends **text only** through strict :8318 Gemini proxy to Google; unchecked by default. No cloud video render and no API billing configured.
- AI-generated outputs are labeled as such. Native files are not deleted by gallery removal. No face replacement/restoration, no beauty filters, no synthetic 60-fps interpolation. Source identity is prompted but cannot be guaranteed.
- Runs persist across UI closure; backend restart adopts known ComfyUI prompt IDs without resubmission. Cancellation is targeted by prompt ID; never use global `/interrupt` for unrelated work.

## Verification

```sh
cd ~/Projects/oryvia-video-studio
.venv/bin/python -m unittest discover -s tests -v
node --check web/app.js
.venv/bin/python build_app.py
codesign --verify --deep --strict '/Applications/Oryvia Video Studio.app'
```

Real render receipts live in `render-verification.json`, `verify-*.json`, `evidence/` and the app job database, not in mock test output. `tests/inspect_video.py` fully decodes a real MP4 and creates consecutive-frame sheets; those checks do not prove perfect identity or full-speed motion quality.

Observed LTX I2V test: 73 frames / 3.041667s, 442s render, 1664×960 generated, 1872×1080 aspect-preserving delivery. The first frame is from the synthetic T2V character, not a real person. Natural head turn and smile but visible slight face drift/softening and limited mid-shot motion. Actual Safari playback advanced to 2.034897s without media error. All frames decoded and inspected as consecutive sheets.

Observed first T2V test: 73 frames / 24 fps / 3.041667 s, 1664×960 generated, 473 s wall time on this Mac, GPU peak 100%. The first old delivery used 1920×1108; corrected export is 1920×1080 with aspect-preserving padding. Review: credible skin, mostly stable face/lighting, head turn and eyelid movement; some overly long eye closure/limited body micro-motion and stiff neck detail. No hands in the shot, so hand quality is **not tested**. This is a narrow portrait test, not proof of Seedance-level general performance.

## Rebuild / maintenance

`.venv` is the small app environment; ComfyUI's own `.venv` handles models. Do not delete the project folder: the installed private app uses it. `uv pip freeze --python .venv/bin/python` records app dependency versions.

No existing ComfyUI source or Hermes inference/proxy configuration was modified. Never restart ComfyUI with an active render. To reopen after reboot just use the installed app.
