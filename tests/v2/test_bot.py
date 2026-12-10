import os
import subprocess
import sys

from slackbot.v2 import bot
from slackbot.v2.analysis_engine import engine
from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration import router
from slackbot.v2.orchestration.router import Decision


def test_importing_the_bot_needs_no_slack_tokens_and_loads_no_pandasai():
    env = {k: v for k, v in os.environ.items() if "SLACK" not in k}
    code = "import sys, slackbot.v2.bot; print('pandasai' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_answer_runs_the_clean_question_through_the_engine(monkeypatch):
    asked = []

    def fake_engine(request):
        asked.append(request.question)
        return EngineResult("number", 7420, "SELECT COUNT(*) FROM users")

    monkeypatch.setattr(engine, "run_question", fake_engine)
    monkeypatch.setattr(router, "route", lambda q, state=None: Decision("answer", q))
    reply = bot.answer("<@U0BOT> How many users signed up in 2024?", thread_id="C1:1", user_id="U42")
    assert asked == ["How many users signed up in 2024?"]
    assert reply == {
        "text": "7,420",
        "route": "answer",
        "sql": "SELECT COUNT(*) FROM users",
        "chart_path": None,
    }


def test_answer_works_without_thread_or_user(monkeypatch):
    monkeypatch.setattr(engine, "run_question", lambda q: EngineResult("string", "ok", None))
    assert bot.answer("How are we doing?")["text"] == "ok"


def test_an_empty_mention_asks_for_a_question_without_calling_the_engine(monkeypatch):
    def fail(question):
        raise AssertionError("engine called")

    monkeypatch.setattr(engine, "run_question", fail)
    reply = bot.answer("<@U0BOT>  ")
    assert reply["route"] == "ask"
    assert "question" in reply["text"]


def test_ask_and_refuse_decisions_reply_without_the_engine(monkeypatch):
    def fail(question):
        raise AssertionError("engine called")

    monkeypatch.setattr(engine, "run_question", fail)
    monkeypatch.setattr(
        router, "route", lambda q, state=None: Decision("refuse", q, text="I can't change data.")
    )
    reply = bot.answer("Change the monthly plan's price to 15 dollars.")
    assert reply == {"text": "I can't change data.", "route": "refuse", "sql": None, "chart_path": None}
