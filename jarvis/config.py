"""
JARVIS configuration.

Every value can be overridden with an environment variable or a `.env` file
placed next to this file (simple KEY=VALUE lines).
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
DATA_DIR.mkdir(exist_ok=True)


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# --- Language model (served locally by Ollama) -----------------------------
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
# gemma4:e4b  -> good default for most laptops (8-16 GB RAM)
# gemma4:e2b  -> low-end laptops / no GPU
# gemma4:12b  -> 16 GB+ RAM or a decent GPU
MODEL = os.getenv("JARVIS_MODEL", "gemma4:e4b")
TEMPERATURE = float(os.getenv("JARVIS_TEMPERATURE", "0.6"))
CONTEXT_TOKENS = int(os.getenv("JARVIS_CONTEXT", "8192"))
HISTORY_TURNS = int(os.getenv("JARVIS_HISTORY_TURNS", "12"))
MAX_TOOL_STEPS = int(os.getenv("JARVIS_MAX_TOOL_STEPS", "4"))

# --- Personality -------------------------------------------------------------
ASSISTANT_NAME = os.getenv("JARVIS_NAME", "JARVIS")
USER_TITLE = os.getenv("JARVIS_USER_TITLE", "sir")  # how JARVIS addresses you
USER_NAME = os.getenv("JARVIS_USER_NAME", "")

# --- Speech-to-text (optional, fully offline) ------------------------------
# Requires `pip install faster-whisper`. If it is missing, the browser's
# built-in speech recognition is used instead.
WHISPER_MODEL = os.getenv("JARVIS_WHISPER_MODEL", "base.en")  # tiny.en / base.en / small.en
WHISPER_DEVICE = os.getenv("JARVIS_WHISPER_DEVICE", "auto")  # auto / cpu / cuda
WAKE_WORD = os.getenv("JARVIS_WAKE_WORD", "jarvis")

# --- Capabilities ------------------------------------------------------------
ALLOW_INTERNET_TOOLS = _bool("JARVIS_ALLOW_INTERNET", True)  # weather, web search, wikipedia
ALLOW_APP_LAUNCH = _bool("JARVIS_ALLOW_APPS", True)
ALLOW_SCREEN_CAPTURE = _bool("JARVIS_ALLOW_SCREEN", True)

# --- Server ------------------------------------------------------------------
HOST = os.getenv("JARVIS_HOST", "127.0.0.1")
PORT = int(os.getenv("JARVIS_PORT", "8765"))
