import asyncio
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import characterswap as CS

ref = Path("/Users/oryvia/.hermes/characters/oryvia/reference_portrait.jpg")
tgt = Path("/Users/oryvia/Movies/Oryvia Video Studio/20261024_082436_ltx_21eafb_1080p.mp4")

job = {
    "id": "cswap_live_verify",
    "type": "character_swap",
    "model": "coreml_neural",
    "quality": "max",
    "face_selector": "large-small",
    "swap_strength": 1.0,
    "preserve_expression": True,
    "expression_factor": 85,
    "use_occlusion": True,
    "source_image": str(ref),
    "target_video": str(tgt),
    "upscale": "1080p",
    "log": [],
    "settings": {
        "output_dir": "/Users/oryvia/Movies/Oryvia Video Studio/tests_swap"
    }
}

async def main():
    print("Starte Character Swap Live-Test auf Apple Silicon (CoreML)...")
    t0 = time.time()
    def report():
        pct = job.get("progress", 0) * 100
        phase = job.get("phase", "")
        print(f"[{pct:.1f}%] {phase}", flush=True)

    out = await CS.run_character_swap_job(
        job=job,
        session=None,
        track_fn=None,
        upload_fn=None,
        persist_fn=report,
        current_tracker={}
    )
    elapsed = time.time() - t0
    print(f"ERFOLGREICH ABGESCHLOSSEN in {elapsed:.1f} s!")
    print(f"Ausgabedatei: {out}")
    probe = CS.ffprobe(out)
    print("Container-Dauer:", probe["format"]["duration"], "Sekunden")
    v_stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
    print(f"Auflösung: {v_stream['width']}x{v_stream['height']}, Frames: {v_stream.get('nb_frames', 'N/A')}")
    print("Decode verifiziert:", job.get("decode_verified"))

if __name__ == "__main__":
    asyncio.run(main())
