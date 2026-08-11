import asyncio
from datetime import datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend import config, memory_store, presence, reminders
from backend.providers import generation_state, get_provider

router = APIRouter()

_clients: set[WebSocket] = set()
_outbox: list[dict] = []  # proactive messages that fired while no window was open
OUTBOX_CAP = 20


async def broadcast(payload: dict):
    # A connected client is not the same as a watching user: hiding the window
    # to the tray leaves this socket open, so the message would render into a
    # window nobody can see. presence knows the difference and raises a native
    # notification instead - the message is still delivered to the chat either
    # way, so the notification is a nudge, not the only copy.
    #
    # Only for actual messages. This socket also carries UI events (the wake
    # word's listening/transcript states), and those must never become toasts.
    if payload.get("type") == "message":
        presence.notify_if_away(config.cfg()["agent_name"], payload.get("text", ""))
    if not _clients:
        _outbox.append(payload)
        del _outbox[:-OUTBOX_CAP]
        return
    for ws in list(_clients):
        try:
            await ws.send_json(payload)
        except Exception:
            _clients.discard(ws)


@router.websocket("/ws/agent")
async def ws_agent(websocket: WebSocket):
    await websocket.accept()
    _clients.add(websocket)
    while _outbox:
        try:
            await websocket.send_json(_outbox.pop(0))
        except Exception:
            break
    asyncio.get_running_loop().create_task(_maybe_greet())
    try:
        while True:
            await websocket.receive_text()  # client never sends; this just detects close
    except WebSocketDisconnect:
        pass
    finally:
        _clients.discard(websocket)


def start():
    asyncio.get_running_loop().create_task(_loop())


async def _loop():
    while True:
        try:
            await _tick()
        except Exception as exc:
            print(f"[heartbeat] tick failed: {exc}")
        await asyncio.sleep(config.cfg()["heartbeat"]["tick_seconds"])


async def _tick():
    if not config.cfg()["heartbeat"]["enabled"]:
        return
    for reminder in reminders.take_due():
        text = await _compose_reminder(reminder)
        await broadcast({"type": "message", "kind": "reminder", "text": text})


async def _wait_idle():
    while generation_state.busy:
        await asyncio.sleep(0.5)


def _persona_system() -> str:
    conf = config.cfg()
    parts = [conf["persona"].replace("{agent_name}", conf["agent_name"])]
    profile = memory_store.profile_contents()
    if profile:
        parts.append("What you know about the user:\n" + "\n".join(f"- {p}" for p in profile))
    return "\n\n".join(parts)


async def _compose(instruction: str, fallback: str) -> str:
    conf = config.cfg()
    try:
        await _wait_idle()
        out = (
            await get_provider().complete(
                conf["models"]["utility"],
                [
                    {"role": "system", "content": _persona_system()},
                    {"role": "user", "content": instruction},
                ],
                options={"num_ctx": 2048},
            )
        ).strip()
        return out or fallback
    except Exception:
        return fallback


async def _compose_reminder(reminder: dict) -> str:
    fallback = f"⏰ Reminder: {reminder['text']}"
    if config.cfg()["heartbeat"]["reminder_style"] != "llm":
        return fallback
    now = datetime.now().strftime("%H:%M")
    return await _compose(
        f"It is {now}. Deliver this reminder the user set for themselves, in one short friendly "
        f'sentence (no markdown): "{reminder["text"]}"',
        fallback,
    )


async def _maybe_greet():
    conf = config.cfg()["heartbeat"]
    if not (conf["enabled"] and conf["daily_greeting"]):
        return
    today = datetime.now().strftime("%Y-%m-%d")
    if reminders.get_app_state("last_greeting_date") == today:
        return
    reminders.set_app_state("last_greeting_date", today)  # set first so we never double-greet
    pending = reminders.list_pending()
    pending_lines = "\n".join(f"- {r['text']} at {r['due_at']}" for r in pending[:5]) or "(none)"
    now = datetime.now().strftime("%A %H:%M")
    text = await _compose(
        f"It is {now} and the user just opened you for the first time today. Greet them warmly in "
        f"1-3 sentences, appropriate to the time of day, using what you know about them. "
        f"Their pending reminders:\n{pending_lines}\nMention reminders only if any exist. No markdown.",
        "",
    )
    if text:
        await broadcast({"type": "message", "kind": "greeting", "text": text})
