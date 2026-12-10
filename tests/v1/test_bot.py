import os
import subprocess
import sys

from slackbot.v1 import bot
from slackbot.v1.analysis_engine import engine
from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.analysis_engine.semantic_layer import TABLES
from slackbot.v1.orchestration import router
from slackbot.v1.orchestration.router import Decision
from slackbot.v1.response.formatter import ERROR_TEXT

# Records every DNS lookup and connection attempt, since a library may swallow the error.
IMPORT_WITHOUT_NETWORK = """
import socket
attempts = []
def record(name):
    def refuse(*args, **kwargs):
        attempts.append(name)
        raise OSError("network is off in this test")
    return refuse
socket.getaddrinfo = record("getaddrinfo")
socket.create_connection = record("create_connection")
socket.socket.connect = record("connect")
import slackbot.v1.bot
import slackbot.v1.slack_app
print(attempts)
"""


def test_import_needs_no_tokens_and_connects_to_nothing():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SLACK_", "V2_SLACK_", "DB_", "OPENAI_"))}
    env.pop("SCARF_NO_ANALYTICS", None)
    env.pop("DO_NOT_TRACK", None)
    out = subprocess.run([sys.executable, "-c", IMPORT_WITHOUT_NETWORK], check=False, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_answer_runs_all_four_subsystems(monkeypatch):
    calls = []

    def fake_run(question, tables, context=None):
        calls.append((question, tables, context))
        return EngineResult(kind="number", value=8123, sql="SELECT COUNT(*) FROM users")

    monkeypatch.setattr(engine, "run", fake_run)
    reply = bot.answer("<@UBOT> How many users signed up in 2024?", thread_id="C1:1.0", user_id="U1")
    assert calls == [("How many users signed up in 2024?", list(TABLES), None)]
    assert reply == {"text": "8,123", "route": "answer", "sql": "SELECT COUNT(*) FROM users", "chart_path": None}


def test_answer_turns_an_engine_crash_into_an_error_reply(monkeypatch):
    def broken_run(question, tables, context=None):
        raise KeyError("DB_HOST")

    monkeypatch.setattr(engine, "run", broken_run)
    reply = bot.answer("What was our total revenue in March 2026?")
    assert reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}


def test_answer_passes_through_ask_and_refuse_without_the_engine(monkeypatch):
    monkeypatch.setattr(router, "route", lambda q, thread_id=None: Decision("refuse", q, text="I can't change data."))
    monkeypatch.setattr(engine, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("engine called")))
    reply = bot.answer("Change the monthly plan's price to 15 dollars.")
    assert reply == {"text": "I can't change data.", "route": "refuse", "sql": None, "chart_path": None}


def test_empty_question_asks_what_to_look_up(monkeypatch):
    monkeypatch.setattr(engine, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("engine called")))
    reply = bot.answer("<@UBOT>  ")
    assert reply["route"] == "ask"
    assert reply["text"]
