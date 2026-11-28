@echo off
REM JARVIS launcher for Windows
cd /d "%~dp0"
setlocal

set MODEL=gemma4:e4b
if exist .env for /f "tokens=1,2 delims==" %%a in (.env) do if "%%a"=="JARVIS_MODEL" set MODEL=%%b

where ollama >nul 2>nul
if errorlevel 1 (
  echo [!] Ollama is not installed. Get it from https://ollama.com/download and run this again.
  pause
  exit /b 1
)

curl -s http://127.0.0.1:11434/api/tags >nul 2>nul
if errorlevel 1 (
  echo [*] Starting Ollama...
  start "" /min ollama serve
  timeout /t 3 >nul
)

ollama list | findstr /b /c:"%MODEL%" >nul
if errorlevel 1 (
  echo [*] Downloading %MODEL% ^(one-time, a few GB^)...
  ollama pull %MODEL%
)

if not exist .venv (
  echo [*] Creating Python environment...
  python -m venv .venv
  .venv\Scripts\python -m pip install -q --upgrade pip
  .venv\Scripts\pip install -q -r requirements.txt
  echo [*] Installing voice extras...
  .venv\Scripts\pip install -q -r requirements-voice.txt || echo [!] Voice extras failed; browser speech will be used instead.
)

.venv\Scripts\python server.py %*
pause
