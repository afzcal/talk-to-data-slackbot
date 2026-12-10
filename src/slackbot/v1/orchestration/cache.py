"""Answer Cache: a repeated question reuses its answer, since the data no longer changes.

Two keys point at an answer: the question as asked (used only in a thread with no
earlier turn, so it needs no context) and the router's standalone question with its
output shape. Only answers are kept, not refusals, questions back, or errors.
"""

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from slackbot.contract import BotReply


@dataclass(frozen=True)
class Cached:
    """A stored answer: the reply, and what's needed to remember or reshape it."""

    reply: BotReply
    result: Any
    decision: Any
    wording: Any


def normalize(question: str) -> str:
    """Lowercase, with punctuation and extra spaces removed, so small differences match."""
    words = re.sub(r"[^\w%$.]+", " ", question.lower()).split()
    return " ".join(word.rstrip(".") for word in words)


class AnswerCache:
    """Answers by key, dropping the oldest past ``max_entries``."""

    def __init__(self, max_entries: int = 500):
        self._entries: OrderedDict[str, Cached] = OrderedDict()
        self._max = max_entries
        self._lock = threading.Lock()

    def get(self, key: str) -> Cached | None:
        """Return the stored answer, or None; an answer whose chart file is gone is dropped."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry.reply["chart_path"] and not Path(entry.reply["chart_path"]).exists():
                del self._entries[key]
                return None
            return entry

    def put(self, key: str, entry: Cached) -> None:
        """Store an answer under a key."""
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = entry
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)
