import logging
import os
import subprocess
import sys

import pytest

from slackbot.v2 import bot
from slackbot.v2.analysis_engine import engine
from slackbot.v2.analysis_engine.engine import EngineRequest, EngineResult
from slackbot.v2.orchestration import router, thread_state
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.orchestration.thread_state import ThreadStateStore

CHURN = Decision(
    "answer",
    "What was the monthly churn rate for paid plans in April 2026?",
    metric="churn_rate",
    definition="Paid subscriptions ending in the month over paid subscriptions active in it.",
    period="April 2026",
    filters=("paid plans",),
    unit="percent",
)


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    monkeypatch.setattr(thread_state, "STORE", ThreadStateStore())


def fail(*args, **kwargs):
    raise AssertionError("should not be called")


def test_importing_the_bot_needs_no_slack_tokens_and_loads_no_pandasai_or_litellm():
    env = {k: v for k, v in os.environ.items() if "SLACK" not in k}
    code = "import sys, slackbot.v2.bot; print('pandasai' in sys.modules, 'litellm' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False False"


def test_an_answer_goes_through_router_engine_and_formatter(monkeypatch):
    routed, asked = [], []

    def fake_route(question, state=None):
        routed.append((question, state))
        return CHURN

    def fake_engine(request):
        asked.append(request)
        return EngineResult("number", 0.0402, "SELECT 1")

    monkeypatch.setattr(router, "route", fake_route)
    monkeypatch.setattr(engine, "run_question", fake_engine)
    reply = bot.answer("<@U0BOT> What was churn in April 2026?", thread_id="C1:1", user_id="U42")
    assert routed == [("What was churn in April 2026?", None)]
    assert asked == [
        EngineRequest(CHURN.question, "churn_rate", CHURN.definition, "April 2026", ("paid plans",), "number")
    ]
    assert reply == {
        "text": "*4.02%*\n_churn_rate · April 2026 · paid plans_",
        "route": "answer",
        "sql": "SELECT 1",
        "chart_path": None,
    }


def test_an_answer_settles_the_thread_state_for_the_next_question(monkeypatch):
    seen = []

    def fake_route(question, state=None):
        seen.append(state)
        return CHURN

    monkeypatch.setattr(router, "route", fake_route)
    monkeypatch.setattr(engine, "run_question", lambda request: EngineResult("number", 0.0402, None))
    bot.answer("What was churn in April 2026?", thread_id="C1:1")
    bot.answer("And in May?", thread_id="C1:1")
    bot.answer("And in May?", thread_id="C1:2")
    assert seen == [None, CHURN.state(), None]


def test_failed_answers_leave_no_thread_state(monkeypatch):
    monkeypatch.setattr(router, "route", lambda question, state=None: CHURN)
    monkeypatch.setattr(engine, "run_question", lambda request: EngineResult("error", None, None, error="x"))
    assert bot.answer("What was churn in April 2026?", thread_id="C1:1")["route"] == "error"
    assert thread_state.STORE.get("C1:1") is None


def test_answer_works_without_thread_or_user(monkeypatch):
    monkeypatch.setattr(router, "route", lambda question, state=None: Decision("answer", question))
    monkeypatch.setattr(engine, "run_question", lambda request: EngineResult("string", "ok", None))
    assert bot.answer("How are we doing?")["text"] == "ok"


@pytest.mark.parametrize(
    "text, route",
    [
        ("hello", "ask"),
        ("<@U0BOT>  ", "ask"),
        ("Change the monthly plan's price to 15 dollars.", "refuse"),
        ("Give me the user IDs of everyone in the EU.", "refuse"),
        ("How much did we refund in 2025?", "refuse"),
    ],
)
def test_rule_checks_reply_without_router_or_engine(monkeypatch, text, route):
    monkeypatch.setattr(router, "route", fail)
    monkeypatch.setattr(engine, "run_question", fail)
    reply = bot.answer(text, thread_id="C1:1")
    assert (reply["route"], reply["sql"], reply["chart_path"]) == (route, None, None)
    assert reply["text"]


@pytest.mark.parametrize("action", ["ask", "refuse"])
def test_ask_and_refuse_from_the_router_skip_the_engine(monkeypatch, action):
    monkeypatch.setattr(router, "route", lambda question, state=None: Decision(action, question, text="Which metric?"))
    monkeypatch.setattr(engine, "run_question", fail)
    reply = bot.answer("How are we doing?", thread_id="C1:1")
    assert reply == {"text": "Which metric?", "route": action, "sql": None, "chart_path": None}
    assert thread_state.STORE.get("C1:1") is None


def test_every_question_logs_the_seconds_of_each_stage(monkeypatch, caplog):
    monkeypatch.setattr(router, "route", lambda question, state=None: CHURN)
    monkeypatch.setattr(engine, "run_question", lambda request: EngineResult("number", 0.0402, None))
    with caplog.at_level(logging.INFO, logger="slackbot.v2.bot"):
        bot.answer("What was churn in April 2026?")
        bot.answer("hello")
    answered, greeted = [r.getMessage() for r in caplog.records if "total=" in r.getMessage()]
    for stage in ("intake=", "router=", "engine=", "response=", "total="):
        assert stage in answered
    assert "intake=" in greeted and "router=" not in greeted


def test_warm_up_loads_the_router_and_the_engine(monkeypatch):
    calls = []
    monkeypatch.setattr(router, "warm_up", lambda: calls.append("router"))
    monkeypatch.setattr(engine, "warm_up", lambda: calls.append("engine"))
    assert bot.warm_up() >= 0
    assert calls == ["router", "engine"]
