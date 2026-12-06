"""Measured M4 Max runtime resource management; never stops unrelated jobs."""
import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path
import aiohttp

COMFY_DIR = Path.home() / "ComfyUI"
COMFY = "http://127.0.0.1:8188"
SUPPORT = Path.home() / "Library/Application Support/OryviaVideoStudio"
LEASE = SUPPORT / "memory-lease.json"
BASE_ENV = {
    "PYTORCH_ENABLE_MPS_FALLBACK": "1",
    "PYTORCH_MPS_HIGH_WATERMARK_RATIO": "0.0",
    "PYTORCH_MPS_LOW_WATERMARK_RATIO": "0.0",
    "PYTORCH_MPS_FORCE_CONTIGUOUS": "1",
    "MTL_SHADER_VALIDATION": "0",
    "METAL_DEBUG_ERROR_MODE": "0",
    "OMP_NUM_THREADS": "12",
    "VECLIB_MAXIMUM_THREADS": "12",
    "MKL_NUM_THREADS": "12",
    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
}
WHITELIST_NODES = [
    "ComfyUI-GGUF",
    "h3-relay",
    "H3-Optimizations",
    "comfyui-SelfLift",
    "comfyui-h3-oneclick-swap",
    "ComfyUI-MiniMaxH3-Context-Loop",
    "ComfyUI-Fantastic-MiniMaxH3-PromptBuilder",
    "ComfyUI-H3-FaceRefine",
    "comfyui-image-detail-contrast",
    "Orion4D_FXMax",
    "comfyui-websocket-reconnect-fix",
    "ComfyUI-KJNodes",
    "ComfyUI-VideoHelperSuite",
    "ComfyUI-Impact-Pack",
    "ComfyUI-Impact-Subpack",
    "comfyui_controlnet_aux",
    "SolarRenderer",
]


async def request(session, method, url, **kw):
    kw.setdefault("timeout", aiohttp.ClientTimeout(total=30))
    async with session.request(method, url, **kw) as r:
        text = await r.text()
        try:
            return r.status, json.loads(text)
        except ValueError:
            return r.status, {"text": text[:2000]}


async def alive(session):
    try:
        status, _ = await request(session, "GET", COMFY + "/system_stats", timeout=aiohttp.ClientTimeout(total=3))
        return status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False


async def has_node(session, node_name: str) -> bool:
    try:
        status, data = await request(session, "GET", f"{COMFY}/object_info/{node_name}", timeout=aiohttp.ClientTimeout(total=5))
        return status == 200 and isinstance(data, dict) and node_name in data
    except Exception:
        return False


async def sanitize_workflow_for_comfy(session, wf: dict) -> dict:
    """If an external ComfyUI instance is running without H3MemoryOptimization loaded, bypass mem_opt gracefully."""
    if "mem_opt" in wf and not await has_node(session, "H3MemoryOptimization"):
        src_link = wf["mem_opt"].get("inputs", {}).get("model", ["attn", 0])
        wf.pop("mem_opt", None)
        for node in wf.values():
            inputs = node.get("inputs", {})
            for k, v in list(inputs.items()):
                if v == ["mem_opt", 0]:
                    inputs[k] = src_link
    return wf


async def ensure_comfy(session):
    if await alive(session):
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "__PYVENV"))}
    env.update(BASE_ENV)
    SUPPORT.mkdir(parents=True, exist_ok=True)
    with (SUPPORT / "comfyui.log").open("a") as log:
        subprocess.Popen(
            [
                str(COMFY_DIR / ".venv/bin/python"),
                "main.py",
                "--listen", "127.0.0.1",
                "--port", "8188",
                "--reserve-vram", "16",
                "--use-pytorch-cross-attention",
                "--preview-method", "none",
                "--offline",
                "--disable-all-custom-nodes",
                "--whitelist-custom-nodes",
                *WHITELIST_NODES,
            ],
            cwd=COMFY_DIR,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    for _ in range(90):
        await asyncio.sleep(2)
        if await alive(session):
            return
    raise RuntimeError("ComfyUI startet nicht; siehe comfyui.log")


async def free_comfy_memory(session):
    """Ask ComfyUI to unload cached models and empty MPS cache when idle."""
    try:
        if await alive(session) and await idle(session):
            await request(session, "POST", COMFY + "/free", json={"unload_models": True, "free_memory": True})
            await asyncio.sleep(1.5)
    except Exception:
        pass


async def idle(session):
    status, q = await request(session, "GET", COMFY + "/queue")
    if status != 200:
        raise RuntimeError("ComfyUI Queue nicht lesbar")
    return not (q.get("queue_running") or q.get("queue_pending"))


async def wait_idle(session, job, bound=43200):
    end = time.monotonic() + bound
    while not await idle(session):
        job["phase"] = "Wartet auf laufende ComfyUI-Aufträge (werden nicht unterbrochen)"
        if time.monotonic() > end:
            raise RuntimeError("ComfyUI ist nach 12 Stunden nicht frei; kein fremder Render wurde unterbrochen")
        await asyncio.sleep(5)


async def acquire_memory(session, job, exclude_port: int | None = None):
    # Lease survives app restart and accumulates ports across a multi-job batch.
    lease = json.loads(LEASE.read_text()) if LEASE.exists() else {"ports": [], "ollama": []}
    for port in (8094, 8092):
        if exclude_port and port == exclude_port:
            continue
        base = f"http://127.0.0.1:{port}"
        try:
            status, health = await request(session, "GET", base + "/health", timeout=aiohttp.ClientTimeout(total=5))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            continue  # runtime not running; no action required
        if status != 200 or not health.get("model_loaded"):
            continue
        sched = health.get("scheduler", {})
        if sched.get("num_running", 0) or sched.get("num_waiting", 0):
            raise RuntimeError(f"Lokales LLM auf Port {port} arbeitet gerade; später erneut starten")
        status, result = await request(session, "POST", base + "/admin/deep-sleep", timeout=aiohttp.ClientTimeout(total=90))
        if status != 200:
            raise RuntimeError(f"vMLX Speicherfreigabe fehlgeschlagen: Port {port}, HTTP {status}")
        _, after = await request(session, "GET", base + "/health", timeout=aiohttp.ClientTimeout(total=10))
        if after.get("model_loaded"):
            raise RuntimeError(f"vMLX auf Port {port} hat den Speicher nicht freigegeben")
        if port not in lease["ports"]:
            lease["ports"].append(port)
        LEASE.write_text(json.dumps(lease))
        job["log"].append(f"vMLX :{port} ist im Deep Sleep")
    try:
        status, ps = await request(session, "GET", "http://127.0.0.1:11434/api/ps", timeout=aiohttp.ClientTimeout(total=5))
    except (aiohttp.ClientError, asyncio.TimeoutError):
        ps = {}
    for model in ps.get("models", []):
        name = model["name"]
        if name not in lease["ollama"]:
            lease["ollama"].append(name)
        LEASE.write_text(json.dumps(lease))
        status, _ = await request(
            session, "POST", "http://127.0.0.1:11434/api/generate",
            json={"model": name, "keep_alive": 0},
            timeout=aiohttp.ClientTimeout(total=90),
        )
        if status != 200:
            raise RuntimeError(f"Ollama Speicherfreigabe fehlgeschlagen: HTTP {status}")
        job["log"].append(f"Ollama {name} entladen; lädt bei der nächsten Nutzung wieder")
    await asyncio.sleep(2)
    return lease


async def release_memory(session, restore, job):
    if not restore:
        job["log"].append("Lokale LLMs bleiben speicherschonend im Deep Sleep; manuell wieder aufweckbar")
        return
    if not LEASE.exists():
        return
    if not await idle(session):
        job["log"].append("Andere ComfyUI-Aufträge laufen; LLM-Wakeup zurückgestellt")
        return
    await request(session, "POST", COMFY + "/free", json={"unload_models": True, "free_memory": True})
    await asyncio.sleep(5)
    lease = json.loads(LEASE.read_text())
    # Waking both 22+28GB models plus OS guarantees memory pressure. Restore ONE only.
    ports = lease.get("ports", [])
    selected = 8094 if 8094 in ports else ports[-1] if ports else None
    if selected:
        status, _ = await request(session, "POST", f"http://127.0.0.1:{selected}/admin/wake", timeout=aiohttp.ClientTimeout(total=180))
        if status != 200:
            job["log"].append(f"LLM-Wakeup fehlgeschlagen: HTTP {status}; Lease bleibt erhalten")
            return
        job["log"].append(f"LLM :{selected} aufgeweckt; andere LLMs bleiben aus Speichergründen im Deep Sleep")
    LEASE.unlink(missing_ok=True)


def telemetry():
    def command(args):
        return subprocess.run(args, capture_output=True, text=True, timeout=7).stdout

    free = command(["memory_pressure", "-Q"])
    percent = re.search(r"free percentage:\s*(\d+)%", free)
    free_pct = int(percent[1]) if percent else None
    ram_total_gb = 64.0
    ram_used_gb = round(ram_total_gb * (100 - free_pct) / 100.0, 1) if free_pct is not None else None

    data = command(["ioreg", "-r", "-c", "AGXAccelerator", "-l"])
    gpu = re.search(r'"Device Utilization %"\s*=\s*(\d+)', data)
    ren = re.search(r'"Renderer Utilization %"\s*=\s*(\d+)', data)
    til = re.search(r'"Tiler Utilization %"\s*=\s*(\d+)', data)

    swap = command(["sysctl", "-n", "vm.swapusage"]).strip()
    swap_used = re.search(r"used\s*=\s*([\d.]+)M", swap)
    swap_used_mb = float(swap_used[1]) if swap_used else 0.0

    return {
        "mem_free_pct": free_pct,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "gpu": int(gpu[1]) if gpu else None,
        "renderer_util": int(ren[1]) if ren else None,
        "tiler_util": int(til[1]) if til else None,
        "swap": swap,
        "swap_used_mb": swap_used_mb,
        "hardware": "Apple M4 Max · 40-Core GPU · 64 GB Unified Memory",
    }
