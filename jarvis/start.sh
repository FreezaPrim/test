#!/usr/bin/env bash
# JARVIS launcher for macOS / Linux
set -e
cd "$(dirname "$0")"

MODEL="${JARVIS_MODEL:-$(grep -s '^JARVIS_MODEL=' .env | cut -d= -f2)}"
MODEL="${MODEL:-gemma4:e4b}"

if ! command -v ollama >/dev/null 2>&1; then
  echo "[!] Ollama is not installed. Get it from https://ollama.com/download and re-run this script."
  exit 1
fi
if ! curl -s http://127.0.0.1:11434/api/tags >/dev/null; then
  echo "[*] Starting Ollama..."
  (ollama serve >/dev/null 2>&1 &)
  sleep 3
fi
if ! ollama list | grep -q "^${MODEL}"; then
  echo "[*] Downloading ${MODEL} (one-time, a few GB)..."
  ollama pull "${MODEL}"
fi

if [ ! -d .venv ]; then
  echo "[*] Creating Python environment..."
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
  echo "[*] Installing voice extras (offline speech recognition)..."
  .venv/bin/pip install -q -r requirements-voice.txt || echo "[!] Voice extras failed; browser speech will be used instead."
fi

exec .venv/bin/python server.py "$@"
