import asyncio

import psutil
import pynvml
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend import memory_worker
from backend.providers import generation_state

router = APIRouter()

pynvml.nvmlInit()
_gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)


def read_stats() -> dict:
    mem = pynvml.nvmlDeviceGetMemoryInfo(_gpu_handle)
    util = pynvml.nvmlDeviceGetUtilizationRates(_gpu_handle)
    vmem = psutil.virtual_memory()
    return {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_used_gb": round((vmem.total - vmem.available) / 1e9, 2),
        "ram_total_gb": round(vmem.total / 1e9, 2),
        "vram_used_gb": round(mem.used / 1e9, 2),
        "vram_total_gb": round(mem.total / 1e9, 2),
        "gpu_util_percent": util.gpu,
        "busy": generation_state.busy,
        "model": generation_state.last_model,
        "tokens_per_sec": round(generation_state.last_tokens_per_sec, 1),
        "memories_saved": memory_worker.saved_total,
    }


@router.websocket("/ws/stats")
async def ws_stats(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(read_stats())
            await asyncio.sleep(0.5 if generation_state.busy else 1.0)
    except WebSocketDisconnect:
        pass
