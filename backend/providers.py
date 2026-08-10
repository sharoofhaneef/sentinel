import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

import httpx

from backend.config import cfg


@dataclass
class GenerationState:
    busy: bool = False
    last_model: str = ""
    last_tokens_per_sec: float = 0.0
    last_updated: float = 0.0


generation_state = GenerationState()

# None until the first embed attempt; False means the last attempt failed
# (typically the embedding model isn't pulled). The UI reads this via /api/memories.
embed_ok: bool | None = None


class LLMProvider(Protocol):
    def stream_chat(
        self, model: str, messages: list[dict], options: dict | None = None
    ) -> AsyncIterator[str]: ...

    def stream_chat_raw(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        options: dict | None = None,
    ) -> AsyncIterator[dict]:
        """Yield whole chat chunks, not just text, so the agent loop can read
        `message.tool_calls` alongside streamed content.

        Chunks currently follow Ollama's shape: {"message": {"content": str,
        "tool_calls": [...]}, "done": bool}. A second provider must translate
        its own stream into that shape. Normalizing this into a typed chunk
        class is the right eventual fix - see ADR-0003.
        """
        ...

    async def complete(
        self, model: str, messages: list[dict], json_schema: dict | None = None, options: dict | None = None
    ) -> str: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaProvider:
    async def stream_chat_raw(
        self, model: str, messages: list[dict], tools: list[dict] | None = None, options: dict | None = None
    ):
        """Yield parsed Ollama chat chunks. Does NOT manage generation_state.busy -
        callers own that (the agent loop keeps busy=True across several calls)."""
        payload = {"model": model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
        if options:
            payload["options"] = options
        async with (
            httpx.AsyncClient(timeout=None) as client,
            client.stream("POST", f"{cfg()['ollama_url']}/api/chat", json=payload) as resp,
        ):
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="replace")
                raise RuntimeError(f"Ollama returned {resp.status_code}: {body[:300]}")
            async for line in resp.aiter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                yield chunk
                if chunk.get("done"):
                    eval_count = chunk.get("eval_count")
                    eval_duration = chunk.get("eval_duration")
                    if eval_count and eval_duration:
                        generation_state.last_tokens_per_sec = eval_count / (eval_duration / 1e9)
                        generation_state.last_updated = time.time()
                    break

    async def stream_chat(self, model: str, messages: list[dict], options: dict | None = None):
        generation_state.busy = True
        generation_state.last_model = model
        try:
            async for chunk in self.stream_chat_raw(model, messages, options=options):
                content = chunk.get("message", {}).get("content", "")
                if content:
                    yield content
        finally:
            generation_state.busy = False

    async def complete(
        self, model: str, messages: list[dict], json_schema: dict | None = None, options: dict | None = None
    ) -> str:
        payload = {"model": model, "messages": messages, "stream": False}
        if json_schema is not None:
            payload["format"] = json_schema
        if options:
            payload["options"] = options
        async with httpx.AsyncClient(timeout=300) as client:
            resp = await client.post(f"{cfg()['ollama_url']}/api/chat", json=payload)
            resp.raise_for_status()
            return resp.json().get("message", {}).get("content", "")

    async def embed(self, texts: list[str]) -> list[list[float]]:
        global embed_ok
        payload = {
            "model": cfg()["models"]["embedding"],
            "input": texts,
            # num_gpu 0 keeps the embedding model off the GPU so the chat model
            # is never evicted from the 4GB of VRAM.
            "options": {"num_gpu": 0},
            "keep_alive": "5m",
        }
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.post(f"{cfg()['ollama_url']}/api/embed", json=payload)
                resp.raise_for_status()
                embeddings = resp.json()["embeddings"]
        except Exception:
            embed_ok = False
            raise
        embed_ok = True
        return embeddings


_ollama = OllamaProvider()


def get_provider() -> LLMProvider:
    name = cfg()["provider"]
    if name == "ollama":
        return _ollama
    raise NotImplementedError(f"Provider '{name}' is not configured yet - only 'ollama' is wired up")
