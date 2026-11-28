"""
The JARVIS brain: builds the prompt, streams Gemma's reply, and runs tools.

Tool calling uses a plain-text protocol, so it works with every Gemma size
(and any other Ollama model):

    <tool>{"name": "get_weather", "args": {"location": "London"}}</tool>
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Awaitable, Callable

import config
from .llm import OllamaClient
from .memory import Memory
from .tools import ToolContext, describe_tools, run_tool

Emit = Callable[[dict], Awaitable[None]]

SYSTEM_PROMPT = """You are {name}, a highly capable personal AI assistant running entirely on {user}'s laptop.
Personality: calm, loyal, quick-witted, with dry British humour. Address the user as "{title}".
Your replies are usually spoken aloud, so keep them short and natural (1-3 sentences) unless the user asks
for detail. Avoid emojis, tables and heavy markdown. Never invent facts you could look up with a tool.

Current local time: {now}

What you remember about the user:
{memory}

## Tools
You can operate the following tools:
{tools}

To use a tool, reply with ONLY this, on its own, and then stop:
<tool>{{"name": "tool_name", "args": {{...}}}}</tool>
You may write one short sentence before it (e.g. "Right away, {title}."). After the tool runs you will
receive its result in a <tool_result> message; use it to answer the user. Use tools whenever they help
(time, weather, maths, opening things, facts about the world, the user's screen). When the user tells you
something worth keeping (name, preferences, important dates), call `remember`."""

_OPEN, _CLOSE = "<tool>", "</tool>"


class ToolCallFilter:
    """Passes streamed text through, but captures a <tool>...</tool> block instead of emitting it."""

    def __init__(self) -> None:
        self.buf = ""
        self.in_tool = False
        self.tool_raw: str | None = None

    def feed(self, chunk: str) -> str:
        if self.tool_raw is not None:  # ignore anything after a completed tool call
            return ""
        self.buf += chunk
        out = ""
        if not self.in_tool:
            idx = self.buf.find(_OPEN)
            if idx < 0:
                keep = next((k for k in range(min(len(_OPEN) - 1, len(self.buf)), 0, -1)
                             if _OPEN.startswith(self.buf[-k:])), 0)
                out, self.buf = self.buf[: len(self.buf) - keep], self.buf[len(self.buf) - keep:]
                return out
            out, self.buf, self.in_tool = self.buf[:idx], self.buf[idx + len(_OPEN):], True
        end = self.buf.find(_CLOSE)
        if end >= 0:
            self.tool_raw, self.buf, self.in_tool = self.buf[:end], "", False
        return out

    def flush(self) -> str:
        if self.in_tool:  # model forgot the closing tag
            self.tool_raw, self.buf, self.in_tool = self.buf, "", False
            return ""
        out, self.buf = self.buf, ""
        return out


def parse_tool_call(raw: str) -> tuple[str, dict] | None:
    raw = re.sub(r"^```(?:json|tool_code)?|```$", "", raw.strip()).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < 0:
        return None
    try:
        data = json.loads(raw[start: end + 1])
    except json.JSONDecodeError:
        return None
    name = data.get("name") or data.get("tool")
    args = data.get("args") or data.get("arguments") or data.get("parameters") or {}
    if not isinstance(name, str) or not isinstance(args, dict):
        return None
    return name, args


class Assistant:
    def __init__(self, llm: OllamaClient, memory: Memory, notify: Callable[[str], Awaitable[None]]):
        self.llm = llm
        self.memory = memory
        self.ctx = ToolContext(memory=memory, notify=notify)
        self.history: list[dict] = []

    def reset(self) -> None:
        self.history.clear()

    def _system_message(self) -> dict:
        return {"role": "system", "content": SYSTEM_PROMPT.format(
            name=config.ASSISTANT_NAME,
            user=config.USER_NAME or "the user",
            title=config.USER_TITLE,
            now=datetime.now().strftime("%A %d %B %Y, %H:%M"),
            memory=self.memory.as_prompt(),
            tools=describe_tools(),
        )}

    async def respond(self, text: str, emit: Emit, images: list[str] | None = None) -> str:
        user_msg: dict[str, Any] = {"role": "user", "content": text}
        if images:
            user_msg["images"] = images
        window = self.history[-config.HISTORY_TURNS * 2:]
        messages = [self._system_message(), *window, user_msg]

        spoken = ""
        for _ in range(config.MAX_TOOL_STEPS + 1):
            flt = ToolCallFilter()
            raw = ""
            async for chunk in self.llm.stream_chat(messages):
                raw += chunk
                visible = flt.feed(chunk)
                if visible:
                    spoken += visible
                    await emit({"type": "token", "text": visible})
            tail = flt.flush()
            if tail:
                spoken += tail
                await emit({"type": "token", "text": tail})

            call = parse_tool_call(flt.tool_raw) if flt.tool_raw is not None else None
            if call is None:
                break

            name, args = call
            await emit({"type": "tool_start", "name": name, "args": args})
            result = await run_tool(name, args, self.ctx)
            new_images = result.pop("_images", None) if isinstance(result, dict) else None
            result_text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            await emit({"type": "tool_end", "name": name, "result": result_text[:500]})

            messages.append({"role": "assistant", "content": raw[: raw.find(_CLOSE) + len(_CLOSE)] if _CLOSE in raw else raw})
            follow: dict[str, Any] = {
                "role": "user",
                "content": f'<tool_result name="{name}">\n{result_text}\n</tool_result>\n'
                           "Now answer the user using this result (or call another tool if needed).",
            }
            if new_images:
                follow["images"] = new_images
            messages.append(follow)
            if spoken and not spoken.endswith((" ", "\n")):
                spoken += " "
                await emit({"type": "token", "text": " "})

        spoken = spoken.strip() or f"My apologies, {config.USER_TITLE}, I seem to have drawn a blank."
        self.history.append({"role": "user", "content": text})  # images are not kept in history
        self.history.append({"role": "assistant", "content": spoken})
        return spoken
