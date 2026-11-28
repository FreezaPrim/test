"""
JARVIS - local personal assistant powered by Google's Gemma (via Ollama).

Run:  python server.py        then open http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import threading
import webbrowser
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import config
from assistant import speech
from assistant.agent import Assistant
from assistant.llm import OllamaClient, OllamaError
from assistant.memory import Memory
from assistant.tools import REGISTRY, system_snapshot

clients: set[WebSocket] = set()
state: dict = {}


async def broadcast(message: dict) -> None:
    for ws in list(clients):
        with contextlib.suppress(Exception):
            await ws.send_json(message)


async def notify(text: str) -> None:
    """Called by tools (e.g. timers) to make JARVIS speak up on his own."""
    await broadcast({"type": "notify", "text": text})


@asynccontextmanager
async def lifespan(app: FastAPI):
    llm = OllamaClient()
    state["llm"] = llm
    state["assistant"] = Assistant(llm, Memory(), notify)
    state["busy"] = asyncio.Lock()
    threading.Thread(target=speech.warm_up, daemon=True).start()  # load Whisper in background
    health = await llm.health()
    if not health["online"]:
        print(f"\n[!] Ollama is not reachable at {config.OLLAMA_URL}. Install it from https://ollama.com and run `ollama serve`.\n")
    elif not health["model_ready"]:
        print(f"\n[!] Model '{config.MODEL}' is not downloaded yet. Run:  ollama pull {config.MODEL}\n")
    yield
    await llm.close()


app = FastAPI(title="JARVIS", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")

ALLOWED_ORIGINS = {f"http://{h}:{config.PORT}" for h in ("127.0.0.1", "localhost", config.HOST)}


def _origin_ok(origin: str | None) -> bool:
    # Block other websites open in your browser from talking to your assistant.
    return origin is None or origin in ALLOWED_ORIGINS


@app.get("/")
async def index():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/api/status")
async def status():
    health = await state["llm"].health()
    return {
        "name": config.ASSISTANT_NAME,
        "user_title": config.USER_TITLE,
        "wake_word": config.WAKE_WORD,
        "llm": health,
        "stt": "whisper" if speech.available() else "browser",
        "tools": [n for n, t in REGISTRY.items() if t.enabled],
    }


@app.get("/api/system")
async def system():
    return await asyncio.to_thread(system_snapshot)


@app.post("/api/transcribe")
async def transcribe(request: Request):
    if not _origin_ok(request.headers.get("origin")):
        raise HTTPException(403, "Forbidden origin")
    if not speech.available():
        raise HTTPException(501, "faster-whisper is not installed")
    audio = await request.body()
    if len(audio) < 1000:
        return {"text": ""}
    text = await asyncio.to_thread(speech.transcribe, audio)
    return {"text": text}


@app.websocket("/ws")
async def chat_socket(ws: WebSocket):
    if not _origin_ok(ws.headers.get("origin")):
        await ws.close(code=1008)
        return
    await ws.accept()
    clients.add(ws)
    assistant: Assistant = state["assistant"]
    current: asyncio.Task | None = None

    async def emit(msg: dict) -> None:
        await ws.send_json(msg)

    async def handle(text: str, images: list[str] | None) -> None:
        async with state["busy"]:
            await emit({"type": "start"})
            try:
                reply = await assistant.respond(text, emit, images)
                await emit({"type": "done", "text": reply})
            except OllamaError as exc:
                await emit({"type": "error", "text": str(exc)})
            except asyncio.CancelledError:
                await emit({"type": "done", "text": "", "cancelled": True})
                raise

    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "chat" and (msg.get("text") or "").strip():
                current = asyncio.create_task(handle(msg["text"].strip(), msg.get("images") or None))
            elif kind == "stop" and current and not current.done():
                current.cancel()
            elif kind == "reset":
                assistant.reset()
                await emit({"type": "reset_ok"})
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(ws)
        if current and not current.done():
            current.cancel()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the JARVIS local assistant")
    parser.add_argument("--no-browser", action="store_true", help="don't open the interface automatically")
    args, _ = parser.parse_known_args()
    url = f"http://127.0.0.1:{config.PORT}"
    print(f"\n  {config.ASSISTANT_NAME} online  ->  {url}   (model: {config.MODEL})\n")
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
