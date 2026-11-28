"""Thin async client for the local Ollama server."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

import config


class OllamaError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, base_url: str = config.OLLAMA_URL, model: str = config.MODEL):
        self.base_url = base_url
        self.model = model
        self._client = httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(300.0, connect=5.0))

    async def close(self) -> None:
        await self._client.aclose()

    async def list_models(self) -> list[str]:
        resp = await self._client.get("/api/tags")
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]

    async def health(self) -> dict:
        """Report whether Ollama is reachable and the configured model is pulled."""
        try:
            models = await self.list_models()
        except Exception as exc:  # noqa: BLE001 - surface any connection problem
            return {"online": False, "model": self.model, "model_ready": False, "error": str(exc)}
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        return {
            "online": True,
            "model": self.model,
            "model_ready": wanted in models or self.model in models,
            "installed": models,
        }

    async def stream_chat(self, messages: list[dict]) -> AsyncIterator[str]:
        """Yield response text chunks as Gemma generates them."""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": "30m",
            "options": {"temperature": config.TEMPERATURE, "num_ctx": config.CONTEXT_TOKENS},
        }
        try:
            async with self._client.stream("POST", "/api/chat", json=payload) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode(errors="replace")
                    raise OllamaError(f"Ollama returned {resp.status_code}: {body[:300]}")
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise OllamaError(data["error"])
                    chunk = data.get("message", {}).get("content", "")
                    if chunk:
                        yield chunk
                    if data.get("done"):
                        break
        except httpx.ConnectError as exc:
            raise OllamaError(
                f"Cannot reach Ollama at {self.base_url}. Is it running? (start it with `ollama serve`)"
            ) from exc
