"""
Tools ("protocols") JARVIS can run on your laptop.

Add your own by decorating a function with @tool. The docstring-style
`description` and `params` are shown to Gemma so it knows when to call it.
A tool may return a string, or a dict. A dict may carry `_images` (a list of
base64 PNG/JPEG strings) that will be shown to the model on its next turn.
"""
from __future__ import annotations

import ast
import asyncio
import base64
import io
import math
import operator
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable

import httpx
import psutil

import config
from .memory import Memory


@dataclass
class ToolContext:
    memory: Memory
    notify: Callable[[str], Awaitable[None]]  # push a message to the UI (and speak it)
    timers: dict[str, asyncio.Task] = field(default_factory=dict)


@dataclass
class Tool:
    name: str
    description: str
    params: dict[str, str]
    func: Callable[..., Any]
    enabled: bool = True


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, params: dict[str, str] | None = None, enabled: bool = True):
    def wrap(func):
        REGISTRY[name] = Tool(name, description, params or {}, func, enabled)
        return func

    return wrap


def describe_tools() -> str:
    lines = []
    for t in REGISTRY.values():
        if not t.enabled:
            continue
        args = ", ".join(f'"{k}": {v}' for k, v in t.params.items()) or "no arguments"
        lines.append(f"- {t.name}: {t.description} Args: {{{args}}}")
    return "\n".join(lines)


async def run_tool(name: str, args: dict, ctx: ToolContext) -> Any:
    t = REGISTRY.get(name)
    if t is None or not t.enabled:
        return f"Error: unknown tool '{name}'. Available: {', '.join(n for n, x in REGISTRY.items() if x.enabled)}"
    try:
        if asyncio.iscoroutinefunction(t.func):
            return await t.func(ctx, **args)
        return await asyncio.to_thread(t.func, ctx, **args)
    except TypeError as exc:
        return f"Error: bad arguments for {name}: {exc}"
    except Exception as exc:  # noqa: BLE001 - report every failure back to the model
        return f"Error while running {name}: {exc}"


# ---------------------------------------------------------------------------
# Time & system
# ---------------------------------------------------------------------------
@tool("get_time", "Current local date and time.")
def get_time(ctx: ToolContext) -> str:
    return datetime.now().strftime("%A %d %B %Y, %H:%M:%S")


def system_snapshot() -> dict:
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(os.path.abspath(os.sep))
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    net = psutil.net_io_counters()
    return {
        "cpu": psutil.cpu_percent(interval=None),
        "cpu_cores": psutil.cpu_count(logical=True),
        "ram": vm.percent,
        "ram_used_gb": round(vm.used / 1e9, 1),
        "ram_total_gb": round(vm.total / 1e9, 1),
        "disk": disk.percent,
        "disk_free_gb": round(disk.free / 1e9, 1),
        "battery": None if battery is None else round(battery.percent),
        "plugged": None if battery is None else battery.power_plugged,
        "uptime_h": round((time.time() - psutil.boot_time()) / 3600, 1),
        "net_sent_mb": round(net.bytes_sent / 1e6, 1),
        "net_recv_mb": round(net.bytes_recv / 1e6, 1),
        "os": f"{platform.system()} {platform.release()}",
    }


@tool("system_status", "Laptop diagnostics: CPU, memory, disk, battery and uptime.")
def system_status(ctx: ToolContext) -> dict:
    snap = system_snapshot()
    top = sorted(
        (p.info for p in psutil.process_iter(["name", "memory_percent"]) if p.info.get("memory_percent")),
        key=lambda p: p["memory_percent"],
        reverse=True,
    )[:5]
    snap["top_memory_processes"] = [f"{p['name']} ({p['memory_percent']:.1f}%)" for p in top]
    return snap


# ---------------------------------------------------------------------------
# Maths
# ---------------------------------------------------------------------------
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_MATH = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
_MATH.update({"abs": abs, "round": round, "min": min, "max": max})


def _safe_eval(node):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _safe_eval(node.left), _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _MATH:
        return _MATH[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _MATH:
        return _MATH[node.func.id](*[_safe_eval(a) for a in node.args])
    raise ValueError("unsupported expression")


@tool("calculate", "Evaluate a maths expression exactly (supports sqrt, sin, log, pi, ...).",
      {"expression": "string, e.g. '17.5 * 4 / sqrt(2)'"})
def calculate(ctx: ToolContext, expression: str) -> str:
    expr = expression.replace("^", "**").replace("×", "*").replace("÷", "/")
    return str(_safe_eval(ast.parse(expr, mode="eval")))


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------
@tool("remember", "Save a lasting fact about the user or their preferences.", {"fact": "string"})
def remember(ctx: ToolContext, fact: str) -> str:
    return ctx.memory.add(fact)


@tool("forget", "Delete remembered facts containing a keyword.", {"keyword": "string"})
def forget(ctx: ToolContext, keyword: str) -> str:
    return ctx.memory.forget(keyword)


# ---------------------------------------------------------------------------
# Timers
# ---------------------------------------------------------------------------
@tool("set_timer", "Start a countdown; JARVIS announces it when it ends.",
      {"minutes": "number (may be fractional)", "label": "string, what the timer is for"})
async def set_timer(ctx: ToolContext, minutes: float, label: str = "Timer") -> str:
    seconds = max(1, int(float(minutes) * 60))

    async def _ring():
        await asyncio.sleep(seconds)
        ctx.timers.pop(label, None)
        await ctx.notify(f"Pardon the interruption, {config.USER_TITLE}. Your timer '{label}' is complete.")

    if label in ctx.timers:
        ctx.timers[label].cancel()
    ctx.timers[label] = asyncio.create_task(_ring())
    return f"Timer '{label}' set for {seconds // 60} min {seconds % 60} s."


@tool("cancel_timer", "Cancel a running timer by its label.", {"label": "string"})
async def cancel_timer(ctx: ToolContext, label: str) -> str:
    task = ctx.timers.pop(label, None)
    if task is None:
        return f"No timer named '{label}'. Running: {list(ctx.timers) or 'none'}"
    task.cancel()
    return f"Timer '{label}' cancelled."


# ---------------------------------------------------------------------------
# Desktop control
# ---------------------------------------------------------------------------
@tool("open_website", "Open a website in the default browser.", {"url": "string, e.g. 'youtube.com'"})
def open_website(ctx: ToolContext, url: str) -> str:
    if not re.match(r"^https?://", url):
        url = "https://" + url.strip()
    webbrowser.open(url)
    return f"Opened {url}"


_APP_ALIASES = {
    "Windows": {
        "calculator": "calc", "notepad": "notepad", "text editor": "notepad", "explorer": "explorer",
        "file explorer": "explorer", "files": "explorer", "terminal": "wt", "command prompt": "cmd",
        "paint": "mspaint", "settings": "ms-settings:", "task manager": "taskmgr",
        "vs code": "code", "vscode": "code", "browser": "https://", "spotify": "spotify:",
    },
    "Darwin": {
        "calculator": "Calculator", "text editor": "TextEdit", "notes": "Notes", "finder": "Finder",
        "files": "Finder", "terminal": "Terminal", "settings": "System Settings", "music": "Music",
        "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "safari": "Safari",
        "spotify": "Spotify", "browser": "Safari", "activity monitor": "Activity Monitor",
    },
    "Linux": {
        "calculator": "gnome-calculator", "text editor": "gedit", "files": "nautilus",
        "file manager": "nautilus", "terminal": "gnome-terminal", "settings": "gnome-control-center",
        "vs code": "code", "vscode": "code", "browser": "xdg-open https://", "system monitor": "gnome-system-monitor",
    },
}


@tool("open_application", "Launch an application on this laptop.",
      {"name": "string, e.g. 'calculator', 'spotify', 'vs code'"}, enabled=config.ALLOW_APP_LAUNCH)
def open_application(ctx: ToolContext, name: str) -> str:
    system = platform.system()
    target = _APP_ALIASES.get(system, {}).get(name.strip().lower(), name.strip())
    if target.startswith("https://") or target == "xdg-open https://":
        webbrowser.open("https://www.google.com")
        return "Opened the web browser."
    if system == "Windows":
        if target.endswith(":"):  # URI schemes such as ms-settings: / spotify:
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["cmd", "/c", "start", "", target], shell=False)
    elif system == "Darwin":
        result = subprocess.run(["open", "-a", target], capture_output=True, text=True)
        if result.returncode != 0:
            return f"Could not open '{name}': {result.stderr.strip()}"
    else:
        exe = shutil.which(target.split()[0])
        if exe is None:
            return f"Could not find an application called '{name}' on this system."
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Launched {name}."


@tool("look_at_screen", "Take a screenshot so you can see and describe what is on the user's screen.",
      enabled=config.ALLOW_SCREEN_CAPTURE)
def look_at_screen(ctx: ToolContext) -> dict | str:
    try:
        import mss  # optional dependency
        from PIL import Image
    except ImportError:
        return "Screen capture needs `pip install mss pillow`."
    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", shot.size, shot.rgb)
    img.thumbnail((1280, 1280))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return {"result": "Screenshot captured; it is attached to the next message.",
            "_images": [base64.b64encode(buf.getvalue()).decode()]}


# ---------------------------------------------------------------------------
# Internet (optional - everything else works fully offline)
# ---------------------------------------------------------------------------
_HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (local-assistant)"}


@tool("get_weather", "Current weather and short forecast for a city.", {"location": "string, city name"},
      enabled=config.ALLOW_INTERNET_TOOLS)
async def get_weather(ctx: ToolContext, location: str = "") -> dict:
    async with httpx.AsyncClient(timeout=10, headers=_HTTP_HEADERS) as client:
        r = await client.get(f"https://wttr.in/{urllib.parse.quote(location)}", params={"format": "j1"})
        r.raise_for_status()
        data = r.json()
    cur = data["current_condition"][0]
    area = data.get("nearest_area", [{}])[0]
    place = ", ".join(x[0]["value"] for x in (area.get("areaName"), area.get("country")) if x)
    return {
        "location": place or location,
        "condition": cur["weatherDesc"][0]["value"],
        "temp_c": cur["temp_C"], "feels_like_c": cur["FeelsLikeC"],
        "humidity": cur["humidity"], "wind_kmh": cur["windspeedKmph"],
        "forecast": [
            {"date": d["date"], "min_c": d["mintempC"], "max_c": d["maxtempC"],
             "summary": d["hourly"][4]["weatherDesc"][0]["value"]}
            for d in data.get("weather", [])[:3]
        ],
    }


@tool("wikipedia", "Look up a factual summary of a topic on Wikipedia.", {"topic": "string"},
      enabled=config.ALLOW_INTERNET_TOOLS)
async def wikipedia(ctx: ToolContext, topic: str) -> str:
    async with httpx.AsyncClient(timeout=10, headers=_HTTP_HEADERS, follow_redirects=True) as client:
        s = await client.get("https://en.wikipedia.org/w/api.php", params={
            "action": "opensearch", "search": topic, "limit": 1, "format": "json"})
        titles = s.json()[1]
        if not titles:
            return f"No Wikipedia article found for '{topic}'."
        r = await client.get(
            "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(titles[0].replace(" ", "_")))
        r.raise_for_status()
    return f"{titles[0]}: {r.json().get('extract', '')}"


@tool("web_search", "Search the web for current information; returns top results.", {"query": "string"},
      enabled=config.ALLOW_INTERNET_TOOLS)
async def web_search(ctx: ToolContext, query: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=10, headers=_HTTP_HEADERS, follow_redirects=True) as client:
            r = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
            r.raise_for_status()
        html = r.text
        titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', html, re.S)
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S)
        clean = lambda s: re.sub(r"<[^>]+>", "", s).replace("&amp;", "&").replace("&#x27;", "'").strip()  # noqa: E731
        results = [f"{i + 1}. {clean(t)} - {clean(s)}" for i, (t, s) in enumerate(zip(titles, snippets))][:5]
        if results:
            return "\n".join(results)
    except Exception:  # noqa: BLE001 - fall back to opening the browser
        pass
    webbrowser.open("https://duckduckgo.com/?q=" + urllib.parse.quote(query))
    return "Could not fetch results directly, so I opened the search in the browser."


@tool("open_search", "Open a web search in the browser for the user to read (Google/YouTube).",
      {"query": "string", "site": "'google' or 'youtube'"})
def open_search(ctx: ToolContext, query: str, site: str = "google") -> str:
    q = urllib.parse.quote(query)
    url = (f"https://www.youtube.com/results?search_query={q}" if site.lower().startswith("you")
           else f"https://www.google.com/search?q={q}")
    webbrowser.open(url)
    return f"Opened {site} results for '{query}'."
