"""Long-term memory: small facts JARVIS keeps about you between sessions."""
from __future__ import annotations

import json
import threading
from datetime import datetime

import config

MEMORY_FILE = config.DATA_DIR / "memory.json"


class Memory:
    def __init__(self, path=MEMORY_FILE):
        self.path = path
        self._lock = threading.Lock()
        self.facts: list[dict] = []
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self.facts = json.loads(self.path.read_text(encoding="utf-8")).get("facts", [])
            except (json.JSONDecodeError, OSError):
                self.facts = []

    def _save(self) -> None:
        self.path.write_text(json.dumps({"facts": self.facts}, indent=2), encoding="utf-8")

    def add(self, fact: str) -> str:
        fact = fact.strip()
        if not fact:
            return "Nothing to remember."
        with self._lock:
            if any(f["text"].lower() == fact.lower() for f in self.facts):
                return "I already knew that."
            self.facts.append({"text": fact, "added": datetime.now().isoformat(timespec="seconds")})
            self._save()
        return f"Stored in memory: {fact}"

    def forget(self, keyword: str) -> str:
        keyword = keyword.strip().lower()
        with self._lock:
            before = len(self.facts)
            self.facts = [f for f in self.facts if keyword not in f["text"].lower()]
            removed = before - len(self.facts)
            self._save()
        return f"Removed {removed} memory item(s) matching '{keyword}'."

    def as_prompt(self) -> str:
        if not self.facts:
            return "(nothing yet)"
        return "\n".join(f"- {f['text']}" for f in self.facts[-50:])
