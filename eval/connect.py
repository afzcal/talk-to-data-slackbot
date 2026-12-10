"""The one place the eval touches your bot.

run_eval.py calls ask_bot() once per question and checks what it returns.

This repo has two versions of the bot. BOT_VERSION picks the one that answers:
    BOT_VERSION=v1 poetry run python eval/run_eval.py
    BOT_VERSION=v2 poetry run python eval/run_eval.py
Both versions' answer() run without Slack and return a BotReply; the eval checks its text.
"""

import importlib
import os

VERSION = os.environ.get("BOT_VERSION", "")
if VERSION not in ("v1", "v2"):
    raise SystemExit(f"Set BOT_VERSION to v1 or v2 (got {VERSION!r}).")

answer = importlib.import_module(f"slackbot.{VERSION}.bot").answer


def ask_bot(question: str) -> str:
    return answer(question)["text"]
