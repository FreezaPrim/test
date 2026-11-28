# J.A.R.V.I.S. — your local AI assistant

A personal assistant inspired by Iron Man's JARVIS that runs **entirely on your laptop**. It uses
Google's **Gemma** models through [Ollama](https://ollama.com), and you talk to it through a holographic
HUD in your browser.

![JARVIS interface](docs/screenshot.png)

## What it can do

| | |
|---|---|
| 🧠 **Local brain** | Gemma 4 (or Gemma 3) via Ollama. No cloud and no API keys. Your conversations stay on your machine. |
| 🎙️ **Voice in** | Push-to-talk (hold **Space**) or a hands-free **"Hey JARVIS"** wake word. Uses offline Whisper when installed. |
| 🔊 **Voice out** | Replies are spoken sentence-by-sentence as they stream in. You pick the voice (a British male voice suits the part). |
| 🛠️ **Protocols (tools)** | Time, system diagnostics, exact maths, timers, open websites & apps, weather, Wikipedia, web search. |
| 👁️ **Vision** | Drag, paste or attach an image, or say *"look at my screen"*, and Gemma will describe what it sees. |
| 💾 **Memory** | Say *"remember that my sister's birthday is 3 May"* and it is kept between sessions (`data/memory.json`). |
| 📊 **Live HUD** | Animated core that reacts to your voice, CPU/RAM/disk/battery telemetry, and a communications log. |

## Quick start

**1. Install Ollama:** https://ollama.com/download (Windows, macOS and Linux).

**2. Install Python 3.10+:** https://python.org (on Windows, tick *"Add Python to PATH"*).

**3. Launch it:**

```bash
# macOS / Linux
cd jarvis
./start.sh

# Windows: double-click start.bat, or run:
start.bat
```

The first run downloads the Gemma model (a few GB), creates a virtual environment and installs dependencies.
Then your browser opens at **http://127.0.0.1:8765**. Click **INITIALIZE** and say hello.

<details>
<summary>Manual setup (if you prefer to do it step by step)</summary>

```bash
ollama pull gemma4:e4b
cd jarvis
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-voice.txt   # optional: offline speech + screen vision
python server.py
```
</details>

## Choosing a Gemma model

| Your laptop | Model | Set in `.env` |
|---|---|---|
| 8 GB RAM, no GPU | `gemma4:e2b` | `JARVIS_MODEL=gemma4:e2b` |
| 16 GB RAM (recommended) | `gemma4:e4b` | *(default)* |
| 32 GB RAM or a GPU with 12 GB+ VRAM | `gemma4:12b` or `gemma4:26b` | `JARVIS_MODEL=gemma4:12b` |
| Older Ollama install | `gemma3:4b` | `JARVIS_MODEL=gemma3:4b` |

Copy `.env.example` to `.env` to change the model, your name, the wake word and more.
Tool calling uses a plain-text protocol, so any Ollama model works, not only Gemma.

## Using it

- **Type** in the command bar, or **hold Space** (when the text box isn't focused) and speak.
- Turn on **WAKE WORD** and just say *"Jarvis, what's the weather in Paris?"*. After it replies, you have a
  few seconds to follow up without saying the wake word again.
- **Esc** interrupts JARVIS mid-sentence. **CLEAR** wipes the conversation (memory is kept).
- Try these:
  - *"Give me a system status report."*
  - *"Set a timer for 10 minutes for the pasta."*
  - *"Open YouTube"* / *"Launch Spotify"* / *"Open the calculator."*
  - *"What's 18% of 2,450?"*
  - *"Remember that I prefer metric units."*
  - *"Look at my screen and tell me what this error means."*
  - *"Who won the last Formula 1 race?"* (uses web search)

### Speech recognition: offline vs browser

| Mode | How | Privacy |
|---|---|---|
| **Whisper (recommended)** | `pip install -r requirements-voice.txt`. The HUD shows `SPEECH: WHISPER (LOCAL)` | 100% offline |
| Browser fallback | Used automatically when Whisper isn't installed (Chrome/Edge) | Chrome sends audio to Google |

`JARVIS_WHISPER_MODEL=tiny.en` is fastest; `small.en` is the most accurate. With a GPU, Whisper uses CUDA automatically.

### Better voices

JARVIS uses your operating system's built-in voices (they work offline):
- **Windows:** Settings › Time & Language › Speech › *Add voices* → English (United Kingdom) gives you "Microsoft George". In Edge, "Microsoft Ryan Online (Natural)" sounds even better, but it is a cloud voice.
- **macOS:** System Settings › Accessibility › Spoken Content › System Voice › *Manage Voices* → English (UK) "Daniel" or "Arthur".

Pick the voice under **SETTINGS** in the HUD.

### Make it feel like an app

Open it in a borderless window:
```bash
# Windows (Edge)              # macOS (Chrome)
msedge --app=http://127.0.0.1:8765     open -na "Google Chrome" --args --app=http://127.0.0.1:8765
```
Add the launcher to your startup programs to have JARVIS greet you at login.

## Adding your own protocols

Tools live in `assistant/tools.py`. Adding one is a few lines:

```python
@tool("spotify_pause", "Pause music playback.")
def spotify_pause(ctx):
    import pyautogui
    pyautogui.press("playpause")
    return "Music paused."
```

Gemma sees the name, description and arguments, and decides when to call it. Restart the server and it appears in the **PROTOCOLS** panel.

## How it works

```
 Browser HUD  ──WebSocket──►  server.py (FastAPI)  ──►  Ollama  ──►  Gemma
   │  ▲                           │
   │  └── spoken reply (TTS)      ├── assistant/agent.py   prompt + tool loop
   └── mic ──► /api/transcribe ──►├── assistant/speech.py  offline Whisper
                                  ├── assistant/tools.py   protocols
                                  └── assistant/memory.py  long-term memory
```

Gemma replies with `<tool>{"name": ..., "args": {...}}</tool>` when it wants to act. The server runs the
tool, feeds the result back, and streams the final answer to the HUD, which speaks it.

## Privacy & safety

- The server only listens on `127.0.0.1`, and it rejects requests from other websites in your browser.
- Internet is used only by the weather, Wikipedia and web-search tools. Set `JARVIS_ALLOW_INTERNET=false`
  for a fully offline assistant.
- Disable app launching or screen capture with `JARVIS_ALLOW_APPS=false` / `JARVIS_ALLOW_SCREEN=false`.

## Troubleshooting

| Problem | Fix |
|---|---|
| CORE light is red | Ollama isn't running: start the Ollama app or run `ollama serve`. |
| CORE light is amber | Model not downloaded: `ollama pull gemma4:e4b`. |
| Replies are slow | Use a smaller model (`gemma4:e2b`) and close heavy apps. The first reply is slower while the model loads. |
| Mic does nothing | Allow microphone access for `127.0.0.1` in your browser's site settings. |
| Wake word triggers randomly | Use headphones, or switch to push-to-talk. |
| `TypeError ... metadata_errors` | `pip install "av<16"` (newer PyAV is incompatible with faster-whisper). |

Run the offline tests with `python -m pytest tests`.
