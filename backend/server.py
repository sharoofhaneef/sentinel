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
    presence,
    reminders,
    routing,
    sessions_store,
    stt,
    tools,
    tts,
    wake_word,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema creation belongs here, not at module scope. At import it fired on
    # `from backend import server`, so no test could reach this module without
    # creating tables in the user's real sentinel.db -- which the suite forbids,
    # and which left the routing wiring below covered by live testing only. In
    # the lifespan it still runs before the first request, and a test can point
    # `config.DB_PATH` at a tmp_path first.
    sessions_store.init_db()
    memory_store.init_db()
    reminders.init_db()
    # Reads the sessions table to find backfill work, so it follows init_db().
    memory_worker.start()
    heartbeat.start()
    tts.warm_up()
    # Needs the running loop to hand detections back to, which is why it starts
    # here rather than at import.
    wake_word.start()
    yield
    wake_word.stop()


app = FastAPI(lifespan=lifespan)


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
        options = {"num_ctx": config.cfg()["context"]["num_ctx"]}
        if routed:
            yield json.dumps({"t": "route", "model": model, "tier": tier}) + "\n"
        streamed_text = False
        try:
            async for event in agent_loop.run(
                model, messages, options, with_tools=(tier == "big"), session_id=req.session_id
            ):
                streamed_text = streamed_text or event.get("t") == "text"
                yield json.dumps(event) + "\n"
        except Exception:
            # Fail up at answer time, not just at routing time. The heuristics
            # route "hi" to the small tier without ever touching the model, so a
            # missing router model surfaces here as a dead stream (found in a
            # live test: the small tier crashed mid-response when the model was
            # not pulled). Only retry when small produced nothing - after text
            # has streamed, a silent model swap would splice two half-answers.
            if tier != "small" or streamed_text:
                raise
            fallback = config.cfg()["models"]["chat_default"]
            yield json.dumps({"t": "route", "model": fallback, "tier": "big"}) + "\n"
            async for event in agent_loop.run(
                fallback, messages, options, with_tools=True, session_id=req.session_id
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
app.include_router(presence.router)

# Static frontend must be mounted last - it's a catch-all for "/".
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
