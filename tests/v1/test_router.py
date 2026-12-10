import json

import pytest

from slackbot.v1.analysis_engine.semantic_layer import TABLES
from slackbot.v1.orchestration import router
from slackbot.v1.orchestration.memory import Turn
from slackbot.v1.orchestration.router import Decision, route

APRIL = Turn(
    question="What was the monthly churn rate for paid plans in April 2026?",
    reply="3.12%",
    route="answer",
    sql="SELECT CAST(a AS NUMERIC) / b FROM subscriptions",
)


@pytest.fixture
def llm(monkeypatch):
    """Stand-in for the router's OpenAI call: returns the queued JSON replies."""
    calls = []

    def use(*replies):
        queue = list(replies)

        def fake_call(messages):
            calls.append(messages)
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply if isinstance(reply, str) else json.dumps(reply)

        monkeypatch.setattr(router, "_call_llm", fake_call)
        return calls

    return use


@pytest.mark.parametrize("greeting", ["hello", "Hi there!", "hey bot", "Good morning", "help", "thanks!", "Thank you so much"])
def test_greetings_get_an_instant_reply_without_the_llm(llm, greeting):
    calls = llm()
    decision = route(greeting)
    assert decision.action == "ask"
    assert decision.text
    assert decision.remember is False
    assert calls == []


def test_a_clear_question_is_answered_with_the_tables_and_shape_the_llm_picked(llm):
    llm({"action": "answer", "reply": "", "question": "What was our total revenue in March 2026?", "follow_up": False,
         "tables": ["payments"], "output": "number", "unit": "usd", "assumed_period": "", "title": ""})
    decision = route("What was our total revenue in March 2026?")
    assert decision == Decision(
        action="answer", question="What was our total revenue in March 2026?", tables=["payments"],
        output="number", unit="usd",
    )


def test_payments_with_users_also_gets_subscriptions_for_the_join(llm):
    llm({"action": "answer", "question": "Revenue by country in 2025", "tables": ["users", "payments"],
         "output": "table", "unit": "usd"})
    assert route("Revenue by country in 2025").tables == ["users", "subscriptions", "payments"]


def test_a_follow_up_is_rewritten_and_carries_the_previous_question_and_sql(llm):
    calls = llm({"action": "answer", "question": "What was the monthly churn rate for paid plans in May 2026?",
                 "follow_up": True, "tables": ["subscriptions"], "output": "number", "unit": "percent"})
    decision = route("And in May?", previous=APRIL)
    assert decision.question == "What was the monthly churn rate for paid plans in May 2026?"
    assert APRIL.question in decision.context
    assert APRIL.sql in decision.context
    assert "same definition" in decision.context
    assert APRIL.question in calls[0][-1]["content"]
    assert "And in May?" in calls[0][-1]["content"]


def test_a_follow_up_to_a_question_back_has_no_sql_context(llm):
    llm({"action": "answer", "question": "What was our total revenue in August 2026?", "follow_up": True,
         "tables": ["payments"], "output": "number", "unit": "usd", "assumed_period": "August 2026"})
    previous = Turn("How are we doing?", "Which measure and period?", "ask")
    decision = route("revenue", previous=previous)
    assert decision.context is None
    assert decision.assumed_period == "August 2026"


def test_vague_question_gets_one_question_back(llm):
    llm({"action": "ask", "reply": "Which measure (revenue, signups, churn, or active users) and which period?"})
    decision = route("How are we doing?")
    assert decision.action == "ask"
    assert decision.text.startswith("Which measure")


def test_refusal_uses_the_llm_reply(llm):
    llm({"action": "refuse", "reply": "There's no refund data. I can show revenue by month instead."})
    decision = route("Show me money we gave back")
    assert decision.action == "refuse"
    assert "revenue by month" in decision.text


def test_ask_or_refuse_without_a_reply_gets_a_default_text(llm):
    llm({"action": "ask", "reply": ""}, {"action": "refuse"})
    assert route("Hmm?").text
    assert route("Do the thing").text


@pytest.mark.parametrize("reply", [RuntimeError("API down"), TimeoutError("slow"), "not json", '{"action": "answer", "quest',
                                   {"action": "dance"}, {"question": "How many trials?"}])
def test_a_router_failure_fails_closed_with_a_short_reply(llm, reply):
    llm(reply)
    decision = route("How many trials started in September 2026?")
    assert decision.action == "error"
    assert decision.text == router.UNREADABLE_TEXT == "I couldn't read that question, please try again."
    assert decision.remember is False


def test_bad_fields_fall_back_to_safe_values(llm):
    llm({"action": "answer", "question": "", "tables": ["refunds"], "output": "pie", "unit": "yen"})
    decision = route("How many users signed up in 2024?")
    assert decision.action == "answer"
    assert decision.question == "How many users signed up in 2024?"
    assert decision.tables == list(TABLES)
    assert (decision.output, decision.unit) == ("text", "none")


def test_system_prompt_describes_every_table_and_the_latest_month(llm):
    calls = llm({"action": "answer", "question": "q", "tables": ["users"]})
    route("How many users signed up in 2024?")
    system = calls[0][0]["content"]
    for table in TABLES:
        assert f"- {table}:" in system
    assert "August 2026" in system
    assert "JSON" in system
    assert "Leave out keys that would be empty or false" in system


@pytest.mark.parametrize(
    "message, assumed, kept",
    [
        ("How many trials started in September 2026?", "September 2026", ""),
        ("And in May?", "May 2026", ""),
        ("What was our total revenue?", "August 2026", "August 2026"),
        ("What was the revenue?", "the latest complete month, August 2026", "the latest complete month, August 2026"),
    ],
)
def test_assumed_period_is_dropped_when_the_message_names_it(llm, message, assumed, kept):
    llm({"action": "answer", "question": f"{message} ({assumed})", "tables": ["payments"], "assumed_period": assumed})
    assert route(message).assumed_period == kept


def test_setup_quiets_litellm_info_logs(monkeypatch):
    import logging

    from slackbot.v1 import llm

    monkeypatch.setattr(llm, "_ready", False)
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.setattr(logging.getLogger("LiteLLM"), "level", logging.NOTSET)
    llm._setup()
    assert logging.getLogger("LiteLLM").level == logging.WARNING


@pytest.mark.parametrize(
    "message, shape",
    [
        ("show it as a table", "table"),
        ("Can you put that in a table?", "table"),
        ("Reformat that", "list"),
        ("make it more readable", "list"),
        ("plot that", "chart"),
        ("Show this as a chart please", "chart"),
        ("show me the SQL", "sql"),
        ("What query did you run?", "sql"),
    ],
)
def test_requests_about_the_last_answer_reshape_it_without_the_llm(llm, message, shape):
    calls = llm()
    decision = route(message, previous=APRIL)
    assert (decision.action, decision.output) == ("reshape", shape)
    assert calls == []


def test_a_new_question_that_asks_for_a_chart_is_not_a_reshape(llm):
    calls = llm({"action": "answer", "question": "Plot monthly revenue for 2025.", "tables": ["payments"], "output": "chart"})
    assert route("Plot monthly revenue for 2025.", previous=APRIL).action == "answer"
    assert len(calls) == 1


def test_without_an_earlier_answer_a_reshape_request_goes_to_the_llm(llm):
    calls = llm({"action": "ask", "reply": "Which answer do you mean?"})
    assert route("show it as a table").action == "ask"
    assert len(calls) == 1


def test_the_llm_can_ask_for_a_reshape_too(llm):
    llm({"action": "reshape", "output": "table"})
    decision = route("could you lay those numbers out in rows and columns", previous=APRIL)
    assert (decision.action, decision.output) == ("reshape", "table")


@pytest.mark.parametrize(
    "message",
    [
        "Can you query churn for June 2026?",
        "What query would give revenue by plan for 2025?",
        "Now show revenue by payment method for that month as a table",
        "What about this year, in a chart?",
        "Plot that for every month of 2025",
    ],
)
def test_a_new_question_that_mentions_a_shape_goes_to_the_llm(llm, message):
    calls = llm({"action": "answer", "question": message, "follow_up": True, "tables": ["payments"], "output": "table"})
    decision = route(message, previous=APRIL)
    assert decision.action == "answer"
    assert len(calls) == 1


def test_the_router_answers_defined_measures_instead_of_asking_how_to_define_them():
    prompt = router.system_prompt()
    assert "never ask how to define" in prompt


@pytest.mark.parametrize("given, kept", [("2025-01-01", "2025-01-01"), ("soon", ""), (None, "")])
def test_the_router_keeps_the_end_of_the_period_asked_about(llm, given, kept):
    llm({"action": "answer", "question": "How many trials started in 2024?", "tables": ["trials"], "period_end": given})
    assert route("How many trials started in 2024?").period_end == kept
    assert "period_end" in router.system_prompt()


@pytest.mark.parametrize(
    "tables, period_end, text",
    [
        (["trials"], "2025-01-01", "Trials data starts in August 2026."),
        (["users", "trials"], "2026-07-01", "Trials data starts in August 2026."),
        (["trials"], "2026-08-01", "Trials data starts in August 2026."),
        (["users"], "2022-01-01", "Users data starts in January 2022."),
        (["trials"], "2026-09-01", None),
        (["payments", "subscriptions"], "2024-01-01", None),
        (["trials"], "", None),
    ],
)
def test_a_period_that_ends_before_a_tables_data_starts_gets_the_data_start(tables, period_end, text):
    decision = Decision("answer", "q", tables=tables, period_end=period_end)
    assert router.before_data(decision) == text
