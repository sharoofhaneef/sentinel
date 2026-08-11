import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend import (
    agent_loop,
    config,
    context,
    hardware_monitor,
    heartbeat,
    memory_store,
    memory_worker,
    reminders,
    routing,
    sessions_store,
    stt,
    tools,
    tts,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    memory_worker.start()
    heartbeat.start()
    yield


app = FastAPI(lifespan=lifespan)
sessions_store.init_db()
memory_store.init_db()
reminders.init_db()


class ChatRequest(BaseModel):
    model: str
    messages: list[dict]
    session_id: str | None = None


@app.get("/api/models")
async def list_models():
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{config.cfg()['ollama_url']}/api/tags")
        resp.raise_for_status()
        return resp.json()


@app.post("/api/chat")
async def chat(req: ChatRequest):
    messages, recalled = await context.assemble(req.session_id, req.messages)

    if req.model == routing.AUTO:
        last_user = next(
            (str(m.get("content", "")) for m in reversed(req.messages) if m.get("role") == "user"),
            "",
        )
        model, tier = await routing.resolve(last_user)
        routed = True
    else:
        # An explicit model pick is never second-guessed.
        model, tier = req.model, "big"
        routed = False

    async def events():
        if routed:
            yield json.dumps({"t": "route", "model": model, "tier": tier}) + "\n"
        async for event in agent_loop.run(
            model,
            messages,
            options={"num_ctx": config.cfg()["context"]["num_ctx"]},
            with_tools=(tier == "big"),
        ):
            yield json.dumps(event) + "\n"

    return StreamingResponse(
        events(), media_type="application/x-ndjson", headers={"X-Recalled": str(recalled)}
    )


app.include_router(config.router)
app.include_router(memory_store.router)
app.include_router(tools.router)
app.include_router(reminders.router)
app.include_router(heartbeat.router)
app.include_router(hardware_monitor.router)
app.include_router(sessions_store.router)
app.include_router(stt.router)
app.include_router(tts.router)

# Static frontend must be mounted last - it's a catch-all for "/".
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
