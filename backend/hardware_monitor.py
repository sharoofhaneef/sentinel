import asyncio

import psutil
import pynvml
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend import memory_worker
from backend.providers import generation_state

router = APIRouter()

# NVML is optional. Machines without an NVIDIA GPU or driver still run the app;
# they just lose the VRAM readout. This used to be a bare nvmlInit() at import
# time, which took the whole server down on any GPU-less machine - including CI.
try:
    pynvml.nvmlInit()
    _gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
except Exception as err:  # pynvml raises NVMLError, but the import itself can fail too
    print(f"[hardware] no NVIDIA GPU detected, VRAM stats disabled ({err})")
    _gpu_handle = None


def read_stats() -> dict:
    vmem = psutil.virtual_memory()
    stats = {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_used_gb": round((vmem.total - vmem.available) / 1e9, 2),
        "ram_total_gb": round(vmem.total / 1e9, 2),
        "vram_used_gb": None,
        "vram_total_gb": None,
        "gpu_util_percent": None,
        "busy": generation_state.busy,
        "model": generation_state.last_model,
        "tokens_per_sec": round(generation_state.last_tokens_per_sec, 1),
        "memories_saved": memory_worker.saved_total,
    }
    if _gpu_handle is not None:
        mem = pynvml.nvmlDeviceGetMemoryInfo(_gpu_handle)
        util = pynvml.nvmlDeviceGetUtilizationRates(_gpu_handle)
        stats["vram_used_gb"] = round(mem.used / 1e9, 2)
        stats["vram_total_gb"] = round(mem.total / 1e9, 2)
        stats["gpu_util_percent"] = util.gpu
    return stats


@router.websocket("/ws/stats")
async def ws_stats(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(read_stats())
            await asyncio.sleep(0.5 if generation_state.busy else 1.0)
    except WebSocketDisconnect:
        pass
