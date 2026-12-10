import json
from types import SimpleNamespace

import pytest

from slackbot.v2.orchestration import router
from slackbot.v2.orchestration.router import Decision, route
from slackbot.v2.orchestration.thread_state import ThreadState

APRIL = ThreadState(
    metric="churn_rate",
    definition="Paid subscriptions ending in the month over paid subscriptions active in it.",
    period="April 2026",
    filters=("paid plans",),
    unit="percent",
    shape="number",
)


class FakeLLM:
    def __init__(self, reply=None, exc=None):
        self.reply, self.exc = reply, exc
        self.messages = None

    def __call__(self, messages):
        self.messages = messages
        if self.exc:
            raise self.exc
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def test_an_answer_carries_the_settled_terms():
    llm = FakeLLM(
        {
            "action": "answer",
            "question": "What was the monthly churn rate for paid plans in May 2026?",
            "metric": "churn_rate",
            "definition": "Paid subscriptions ending in the month over paid subscriptions active in it.",
            "period": "May 2026",
            "filters": ["paid plans"],
            "unit": "percent",
            "shape": "number",
        }
    )
    decision = route("And in May?", APRIL, complete=llm)
    assert decision == Decision(
        action="answer",
        question="What was the monthly churn rate for paid plans in May 2026?",
        metric="churn_rate",
        definition="Paid subscriptions ending in the month over paid subscriptions active in it.",
        period="May 2026",
        filters=("paid plans",),
        unit="percent",
        shape="number",
    )
    assert decision.state() == ThreadState(
        metric="churn_rate",
        definition="Paid subscriptions ending in the month over paid subscriptions active in it.",
        period="May 2026",
        filters=("paid plans",),
        unit="percent",
        shape="number",
    )


def test_a_chart_answer_keeps_its_title_and_axis_label():
    llm = FakeLLM(
        {
            "action": "answer",
            "question": "What was revenue in each month of 2025?",
            "metric": "revenue",
            "definition": "Cash collected.",
            "period": "2025",
            "filters": [],
            "unit": "usd",
            "shape": "chart",
            "chart_title": "Monthly revenue, 2025",
            "y_label": "Revenue (USD)",
        }
    )
    decision = route("Plot monthly revenue for 2025.", complete=llm)
    assert (decision.shape, decision.chart_title, decision.y_label) == ("chart", "Monthly revenue, 2025", "Revenue (USD)")


@pytest.mark.parametrize("action", ["ask", "refuse"])
def test_ask_and_refuse_carry_their_reply(action):
    llm = FakeLLM({"action": action, "reply": "Do you mean revenue, active paid subscriptions, or churn rate?"})
    decision = route("How are we doing?", complete=llm)
    assert decision.action == action
    assert decision.text == "Do you mean revenue, active paid subscriptions, or churn rate?"


def test_ask_without_a_reply_still_asks_something():
    decision = route("How are we doing?", complete=FakeLLM({"action": "ask"}))
    assert decision.action == "ask" and decision.text


def test_the_prompt_gets_the_thread_state_and_the_message_as_data():
    llm = FakeLLM({"action": "answer", "question": "q"})
    route("And in May?", APRIL, complete=llm)
    system, user = llm.messages
    assert system["role"] == "system" and "August 2026" in system["content"]
    assert json.loads(user["content"]) == {"thread_state": APRIL.to_prompt(), "message": "And in May?"}


def test_without_thread_state_the_prompt_says_so():
    llm = FakeLLM({"action": "answer", "question": "q"})
    route("How many users signed up in 2024?", complete=llm)
    assert json.loads(llm.messages[1]["content"])["thread_state"] is None


@pytest.mark.parametrize(
    "llm",
    [FakeLLM("not json"), FakeLLM(exc=TimeoutError("slow")), FakeLLM({"action": "maybe"}), FakeLLM(["a", "list"])],
)
def test_a_broken_router_falls_back_to_answering_the_question_as_asked(llm):
    decision = route("How many users signed up in 2024?", complete=llm)
    assert decision == Decision(action="answer", question="How many users signed up in 2024?")


def test_unknown_units_and_shapes_are_cleaned():
    llm = FakeLLM({"action": "answer", "question": "q", "unit": "dollars", "shape": "pie", "filters": "paid"})
    decision = route("q", complete=llm)
    assert (decision.unit, decision.shape, decision.filters) == ("other", "number", ())


def test_an_answer_without_a_question_keeps_the_original():
    decision = route("How many users signed up in 2024?", complete=FakeLLM({"action": "answer"}))
    assert decision.question == "How many users signed up in 2024?"


def test_the_default_llm_call_asks_for_json_at_temperature_zero(monkeypatch):
    import litellm

    calls = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        message = SimpleNamespace(content='{"action": "ask", "reply": "Which metric?"}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(litellm, "completion", fake_completion)
    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    decision = route("How are we doing?")
    assert decision.text == "Which metric?"
    assert calls[0]["model"] == "gpt-test"
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert calls[0]["temperature"] == 0



def test_warm_up_makes_one_tiny_llm_call_to_open_the_connection(monkeypatch):
    import litellm

    calls = []
    monkeypatch.setattr(litellm, "completion", lambda **kwargs: calls.append(kwargs))
    router.warm_up()
    assert len(calls) == 1 and calls[0]["max_tokens"] == 1


def test_a_failed_warm_up_call_is_only_logged(monkeypatch, caplog):
    import litellm

    def down(**kwargs):
        raise ConnectionError("no network")

    monkeypatch.setattr(litellm, "completion", down)
    router.warm_up()
    assert "ConnectionError" in caplog.text


def test_a_listed_metric_takes_its_definition_from_the_list():
    decision = route("What was churn in April 2026?", complete=FakeLLM({"action": "answer", "metric": "churn_rate"}))
    assert decision.definition == router.DEFINITIONS["churn_rate"]
    assert router.DEFINITIONS["churn_rate"] in router.SYSTEM_PROMPT


def test_the_routers_own_definition_wins_for_an_unlisted_metric():
    llm = FakeLLM({"action": "answer", "metric": "avg_session_minutes", "definition": "Mean duration_minutes."})
    assert route("q", complete=llm).definition == "Mean duration_minutes."


def test_the_router_call_is_capped_in_length(monkeypatch):
    import litellm

    calls = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        message = SimpleNamespace(content='{"action": "ask", "reply": "Which metric?"}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(litellm, "completion", fake_completion)
    route("How are we doing?")
    assert calls[0]["max_tokens"] == router.MAX_TOKENS
