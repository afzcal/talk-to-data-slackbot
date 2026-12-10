import json
import logging
import os
import subprocess
import sys

import pandas as pd
import pytest

from slackbot.v1 import bot
from slackbot.v1.analysis_engine import engine
from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.orchestration import router
from slackbot.v1.orchestration.cache import AnswerCache
from slackbot.v1.orchestration.memory import ThreadMemory
from slackbot.v1.orchestration.router import Decision
from slackbot.v1.response import formatter
from slackbot.v1.response.checks import ERROR_TEXT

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

ROUTE = router.route

APRIL = Decision(
    action="answer",
    question="What was the monthly churn rate for paid plans in April 2026?",
    tables=["subscriptions"],
    output="number",
    unit="percent",
)


def no_engine(*args, **kwargs):
    raise AssertionError("engine called")


@pytest.fixture(autouse=True)
def fresh_memory(monkeypatch):
    monkeypatch.setattr(bot, "_memory", ThreadMemory())
    monkeypatch.setattr(bot, "_cache", AnswerCache())


@pytest.fixture
def routes(monkeypatch):
    """Replace the router's decision and record what it was given."""

    def use(decision):
        seen = []

        def fake_route(question, previous=None):
            seen.append((question, previous))
            return decision

        monkeypatch.setattr(router, "route", fake_route)
        return seen

    return use


def test_import_needs_no_tokens_and_connects_to_nothing():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SLACK_", "V2_SLACK_", "DB_", "OPENAI_"))}
    env.pop("SCARF_NO_ANALYTICS", None)
    env.pop("DO_NOT_TRACK", None)
    out = subprocess.run([sys.executable, "-c", IMPORT_WITHOUT_NETWORK], check=False, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_answer_runs_all_four_subsystems_and_logs_each_stage(monkeypatch, routes, caplog):
    calls = []

    def fake_run(question, tables, context=None, output_type=None):
        calls.append((question, tables, context, output_type))
        return EngineResult(kind="number", value=8123, sql="SELECT COUNT(*) FROM users")

    routes(Decision("answer", "How many users signed up in 2024?", tables=["users"], output="number", unit="count"))
    monkeypatch.setattr(engine, "run", fake_run)
    with caplog.at_level(logging.INFO, logger=bot.logger.name):
        reply = bot.answer("<@UBOT> How many users signed up in 2024?", thread_id="C1:1.0", user_id="U1")
    assert calls == [("How many users signed up in 2024?", ["users"], None, None)]
    assert reply["text"].startswith("The answer is 8,123.\n_Period:")
    assert (reply["route"], reply["sql"], reply["chart_path"]) == ("answer", "SELECT COUNT(*) FROM users", None)
    line = caplog.records[-1].getMessage()
    for stage in ("intake", "router", "engine", "response", "total"):
        assert f"{stage} " in line


def test_charts_and_tables_ask_the_engine_for_rows(monkeypatch, routes):
    calls = []
    monkeypatch.setattr(engine, "run", lambda q, t, c=None, o=None: calls.append(o) or EngineResult("string", "x", None))
    routes(Decision("answer", "Monthly revenue for 2025", tables=["payments"], output="chart", unit="usd"))
    bot.answer("Plot monthly revenue for 2025.")
    routes(Decision("answer", "Revenue by method in 2024", tables=["payments"], output="table", unit="usd"))
    bot.answer("How much revenue came from each payment method in 2024?")
    assert calls == ["dataframe", "dataframe"]


def test_guardrails_refuse_before_the_router_and_engine(monkeypatch, routes):
    seen = routes(APRIL)
    monkeypatch.setattr(engine, "run", no_engine)
    reply = bot.answer("Give me the user IDs of everyone in the EU.", thread_id="C1:1.0")
    assert reply["route"] == "refuse"
    assert "counts" in reply["text"]
    assert seen == []


def test_change_requests_are_refused_without_any_model(monkeypatch, routes):
    seen = routes(APRIL)
    monkeypatch.setattr(engine, "run", no_engine)
    reply = bot.answer("Change the monthly plan's price to 15 dollars.")
    assert reply["route"] == "refuse"
    assert "read-only" in reply["text"]
    assert seen == []


def test_greeting_needs_no_llm_or_engine(monkeypatch):
    monkeypatch.setattr(router, "_call_llm", no_engine)
    monkeypatch.setattr(engine, "run", no_engine)
    reply = bot.answer("hello", thread_id="C1:1.0")
    assert reply["route"] == "ask"
    assert "Beam's data" in reply["text"]


def test_ask_and_refuse_from_the_router_skip_the_engine(monkeypatch, routes):
    monkeypatch.setattr(engine, "run", no_engine)
    routes(Decision("ask", "How are we doing?", text="Which measure and period?"))
    assert bot.answer("How are we doing?") == {"text": "Which measure and period?", "route": "ask", "sql": None, "chart_path": None}


def test_follow_up_gets_the_previous_turn_from_thread_memory(monkeypatch, routes):
    monkeypatch.setattr(engine, "run", lambda *a, **k: EngineResult("number", 0.0312, "SELECT churn"))
    routes(APRIL)
    first = bot.answer("What was the monthly churn rate for paid plans in April 2026?", thread_id="C1:1.0")
    seen = routes(APRIL)
    bot.answer("And in May?", thread_id="C1:1.0")
    question, previous = seen[0]
    assert question == "And in May?"
    assert previous.question == APRIL.question
    assert previous.sql == "SELECT churn"
    assert previous.reply == first["text"]


def test_other_threads_start_without_memory(monkeypatch, routes):
    monkeypatch.setattr(engine, "run", lambda *a, **k: EngineResult("number", 0.0312, "SELECT churn"))
    routes(APRIL)
    bot.answer("What was the monthly churn rate for paid plans in April 2026?", thread_id="C1:1.0")
    seen = routes(APRIL)
    bot.answer("And in May?", thread_id="C1:2.0")
    assert seen[0][1] is None


def test_greetings_dont_replace_the_thread_memory(monkeypatch, routes):
    monkeypatch.setattr(engine, "run", lambda *a, **k: EngineResult("number", 0.0312, "SELECT churn"))
    routes(APRIL)
    bot.answer("What was the monthly churn rate for paid plans in April 2026?", thread_id="C1:1.0")
    routes(Decision("ask", "thanks", text="You're welcome.", remember=False))
    bot.answer("thanks", thread_id="C1:1.0")
    assert bot._memory.get("C1:1.0").question == APRIL.question


def test_answer_turns_an_engine_crash_into_an_error_reply(monkeypatch, routes):
    def broken_run(*args, **kwargs):
        raise KeyError("DB_HOST")

    routes(Decision("answer", "What was our total revenue in March 2026?", tables=["payments"]))
    monkeypatch.setattr(engine, "run", broken_run)
    reply = bot.answer("What was our total revenue in March 2026?")
    assert reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}


def test_empty_question_asks_what_to_look_up(monkeypatch):
    monkeypatch.setattr(engine, "run", no_engine)
    reply = bot.answer("<@UBOT>  ")
    assert reply["route"] == "ask"
    assert reply["text"]


def test_warm_up_warms_the_engine_and_the_router(monkeypatch):
    calls = []
    monkeypatch.setattr(engine, "warm_up", lambda: calls.append("engine"))
    monkeypatch.setattr(router, "warm_up", lambda: calls.append("router"))
    bot.warm_up()
    assert calls == ["engine", "router"]


METHODS = pd.DataFrame({"method": ["card", "paypal"], "revenue": [185530.0, 76960.0]})
BY_METHOD = Decision("answer", "How much revenue came from each payment method in 2024?", tables=["payments"],
                     output="table", unit="usd")


def counting_engine(monkeypatch, result):
    calls = []
    monkeypatch.setattr(engine, "run", lambda *a, **k: calls.append(a) or result)
    return calls


def test_show_it_as_a_chart_reshapes_the_last_answer_without_the_engine(monkeypatch, routes):
    calls = counting_engine(monkeypatch, EngineResult("dataframe", METHODS, "SELECT method, SUM(amount_usd)"))
    routes(BY_METHOD)
    bot.answer("How much revenue came from each payment method in 2024?", thread_id="C1:1.0")
    drawn = []
    monkeypatch.setattr(formatter, "draw_chart", lambda df, title, unit: drawn.append(title) or "/abs/c.png")
    monkeypatch.setattr(router, "route", ROUTE)
    reply = bot.answer("show it as a chart", thread_id="C1:1.0")
    assert len(calls) == 1
    assert reply["chart_path"] == "/abs/c.png"
    assert drawn == [BY_METHOD.question]
    assert "$185,530" in reply["text"]


def test_show_me_the_sql_returns_the_last_answers_sql(monkeypatch, routes):
    counting_engine(monkeypatch, EngineResult("dataframe", METHODS, "SELECT method, SUM(amount_usd)"))
    routes(BY_METHOD)
    bot.answer("How much revenue came from each payment method in 2024?", thread_id="C1:1.0")
    monkeypatch.setattr(router, "route", ROUTE)
    reply = bot.answer("show me the SQL", thread_id="C1:1.0")
    assert "SELECT method, SUM(amount_usd)" in reply["text"]
    assert reply["sql"] == "SELECT method, SUM(amount_usd)"


def test_a_repeated_question_in_a_new_thread_comes_from_the_cache(monkeypatch, routes):
    calls = counting_engine(monkeypatch, EngineResult("number", 91632.0, "SELECT SUM(amount_usd)"))
    seen = routes(Decision("answer", "What was our total revenue in March 2026?", tables=["payments"], unit="usd"))
    first = bot.answer("What was our total revenue in March 2026?", thread_id="C1:1.0")
    second = bot.answer("what was our total revenue in march 2026", thread_id="C1:2.0")
    assert first == second
    assert len(calls) == 1
    assert len(seen) == 1


def test_the_same_standalone_question_reuses_the_answer(monkeypatch, routes):
    calls = counting_engine(monkeypatch, EngineResult("number", 91632.0, "SELECT SUM(amount_usd)"))
    routes(Decision("answer", "What was our total revenue in March 2026?", tables=["payments"], unit="usd"))
    bot.answer("What was our total revenue in March 2026?", thread_id="C1:1.0")
    bot.answer("Revenue for March 2026, please", thread_id="C1:2.0")
    assert len(calls) == 1


def test_errors_are_not_cached(monkeypatch, routes):
    calls = counting_engine(monkeypatch, EngineResult("error", None, None, error="RuntimeError"))
    routes(Decision("answer", "What was our total revenue in March 2026?", tables=["payments"]))
    bot.answer("What was our total revenue in March 2026?", thread_id="C1:1.0")
    bot.answer("What was our total revenue in March 2026?", thread_id="C1:2.0")
    assert len(calls) == 2


def test_every_question_goes_to_the_log(monkeypatch, routes, question_log_in_tmp):
    counting_engine(monkeypatch, EngineResult("number", 91632.0, "SELECT SUM(amount_usd)"))
    routes(Decision("answer", "What was our total revenue in March 2026?", tables=["payments"], unit="usd"))
    bot.answer("What was our total revenue in March 2026?", thread_id="C1:1.0", user_id="U1")
    bot.answer("Change the monthly plan's price to 15 dollars.")
    lines = [json.loads(line) for line in question_log_in_tmp.read_text().splitlines()]
    assert [line["route"] for line in lines] == ["answer", "refuse"]
    assert lines[0]["sql"] == "SELECT SUM(amount_usd)"
    assert lines[0]["user_id"] == "U1"
    assert set(lines[0]["seconds"]) == {"intake", "router", "engine", "response", "total"}
    assert "$91,632" in lines[0]["answer"]


def test_a_router_failure_gets_a_short_error_reply_and_skips_the_engine(monkeypatch):
    def down(messages):
        raise TimeoutError("router timed out")

    monkeypatch.setattr(router, "_call_llm", down)
    monkeypatch.setattr(engine, "run", no_engine)
    reply = bot.answer("What was our total revenue in March 2026?", thread_id="C1:1.0")
    assert reply == {"text": router.UNREADABLE_TEXT, "route": "error", "sql": None, "chart_path": None}
    assert bot._memory.get("C1:1.0") is None


FAKE_KEY = "sk-test-not-a-real-key-0123456789"
FAKE_HOST = "db.example-host.internal"


@pytest.mark.parametrize(
    "result",
    [
        EngineResult("string", f"The setting is {FAKE_KEY}.", "SELECT 1"),
        EngineResult("dataframe", pd.DataFrame({"market": ["US"], "model": [FAKE_KEY]}), "SELECT market"),
        EngineResult("number", 3, f"SELECT COUNT(*) FROM users WHERE '{FAKE_HOST}' <> ''"),
    ],
)
def test_a_reply_holding_a_secret_value_is_replaced_by_an_error(monkeypatch, routes, question_log_in_tmp, result):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.setenv("DB_HOST", FAKE_HOST)
    routes(Decision("answer", "How many users signed up in each market in 2024?", tables=["users"], output="table"))
    monkeypatch.setattr(engine, "run", lambda *a, **k: result)
    reply = bot.answer("How many users signed up in each market in 2024?", thread_id="C1:1.0")
    assert reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}
    assert FAKE_KEY not in question_log_in_tmp.read_text()
    assert FAKE_HOST not in question_log_in_tmp.read_text()
    assert bot._memory.get("C1:1.0") is None
    assert bot.answer("How many users signed up in each market in 2024?", thread_id="C1:2.0")["route"] == "error"


def test_short_settings_with_key_in_the_name_are_not_treated_as_secrets(monkeypatch, routes):
    monkeypatch.setenv("TOKENIZERS_PARALLELISM", "false")
    monkeypatch.setenv("SOME_KEY", "3")
    routes(Decision("answer", "How many users signed up in 2024?", tables=["users"], output="number", unit="count"))
    monkeypatch.setattr(engine, "run", lambda *a, **k: EngineResult("number", 3, "SELECT false"))
    assert bot.answer("How many users signed up in 2024?")["route"] == "answer"


def broken_format(*args, **kwargs):
    raise ValueError("Axis limits cannot be NaN or Inf")


def test_a_failure_while_formatting_still_gets_an_error_reply(monkeypatch, routes, question_log_in_tmp):
    routes(BY_METHOD)
    counting_engine(monkeypatch, EngineResult("dataframe", METHODS, "SELECT method, SUM(amount_usd)"))
    monkeypatch.setattr(bot, "format_reply", broken_format)
    reply = bot.answer("How much revenue came from each payment method in 2024?", thread_id="C1:1.0")
    assert reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}
    assert json.loads(question_log_in_tmp.read_text().splitlines()[-1])["error"] == "ValueError"


def test_a_failure_while_reshaping_still_gets_an_error_reply(monkeypatch, routes):
    counting_engine(monkeypatch, EngineResult("dataframe", METHODS, "SELECT method, SUM(amount_usd)"))
    routes(BY_METHOD)
    bot.answer("How much revenue came from each payment method in 2024?", thread_id="C1:1.0")
    monkeypatch.setattr(router, "route", ROUTE)
    monkeypatch.setattr(bot, "format_reply", broken_format)
    reply = bot.answer("show it as a chart", thread_id="C1:1.0")
    assert (reply["text"], reply["route"]) == (ERROR_TEXT, "error")


def test_a_period_before_the_data_starts_says_when_it_starts_without_the_engine(monkeypatch, routes):
    monkeypatch.setattr(engine, "run", no_engine)
    routes(Decision("answer", "How many trials started in 2024?", tables=["trials"], output="number", unit="count",
                    period_end="2025-01-01"))
    reply = bot.answer("How many trials started in 2024?")
    assert (reply["text"], reply["route"]) == ("Trials data starts in August 2026.", "answer")


def test_a_period_inside_the_data_goes_to_the_engine(monkeypatch, routes):
    calls = []
    monkeypatch.setattr(engine, "run", lambda *a, **k: calls.append(a) or EngineResult("number", 893, "SELECT 1"))
    monkeypatch.setattr(formatter, "write", lambda *a, **k: formatter.Wording("{value} trials.", "Trials."))
    routes(Decision("answer", "How many trials started in August 2026?", tables=["trials"], output="number",
                    unit="count", period_end="2026-09-01"))
    bot.answer("How many trials started in August 2026?")
    assert len(calls) == 1


def test_none_found_is_not_cached(monkeypatch, routes):
    calls = []
    monkeypatch.setattr(engine, "run", lambda *a, **k: calls.append(a) or EngineResult("number", None, "SELECT 1"))
    routes(APRIL)
    first = bot.answer("What was churn for the gold plan?")
    second = bot.answer("What was churn for the gold plan?")
    assert first["text"].startswith("None found") and second["text"].startswith("None found")
    assert len(calls) == 2
