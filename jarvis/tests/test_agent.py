"""Offline tests for the agent loop (no Ollama needed). Run: python -m pytest tests"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assistant.agent import Assistant, ToolCallFilter, parse_tool_call  # noqa: E402
from assistant.memory import Memory  # noqa: E402
from assistant.tools import calculate  # noqa: E402


def feed_all(chunks):
    f = ToolCallFilter()
    out = "".join(f.feed(c) for c in chunks) + f.flush()
    return out, f.tool_raw


def test_plain_text_passes_through():
    out, raw = feed_all(["Hello ", "sir, 3 < 4 ", "indeed."])
    assert out == "Hello sir, 3 < 4 indeed."
    assert raw is None


def test_tool_call_split_across_chunks_is_hidden():
    out, raw = feed_all(["Right away. <to", 'ol>{"name": "get_time",', ' "args": {}}</t', "ool> ignored"])
    assert out == "Right away. "
    assert parse_tool_call(raw) == ("get_time", {})


def test_unterminated_tool_call():
    out, raw = feed_all(['<tool>```json\n{"name":"calculate","args":{"expression":"2+2"}}\n```'])
    assert out == ""
    assert parse_tool_call(raw) == ("calculate", {"expression": "2+2"})


def test_calculator_is_safe():
    assert calculate(None, "2^10 + sqrt(16)") == "1028.0"
    try:
        calculate(None, "__import__('os').system('echo hi')")
    except ValueError:
        pass
    else:
        raise AssertionError("unsafe expression was evaluated")


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def stream_chat(self, messages):
        self.calls.append(messages)
        for word in self.replies.pop(0).split(" "):
            yield word + " "


def test_agent_runs_tool_then_answers(tmp_path):
    llm = FakeLLM(['One moment. <tool>{"name": "calculate", "args": {"expression": "6*7"}}</tool>',
                   "The answer is 42, sir."])
    events = []

    async def emit(e):
        events.append(e)

    async def notify(_):
        pass

    bot = Assistant(llm, Memory(tmp_path / "m.json"), notify)
    reply = asyncio.run(bot.respond("what is 6 times 7", emit))
    assert "42" in reply and "<tool>" not in reply
    assert any(e["type"] == "tool_end" and e["result"] == "42" for e in events)
    assert "tool_result" in llm.calls[1][-1]["content"]
