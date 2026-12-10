import json
from types import SimpleNamespace

import pandas as pd
import pytest

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import METRICS, Decision
from slackbot.v2.response import sentence
from slackbot.v2.response.formatter import present

CHURN = Decision(
    "answer",
    "What was the monthly churn rate for paid plans in April 2026?",
    metric="churn_rate",
    label=METRICS["churn_rate"].label,
    definition=METRICS["churn_rate"].definition,
    period="April 2026",
    filters=("paid plans",),
    unit="percent",
)
CHURN_SHOWN = present(
    EngineResult("dataframe", pd.DataFrame({"churn_rate": [0.040185], "churned_subscriptions": [322], "active_subscriptions": [8013]}), "SELECT 1"),
    CHURN,
)
DEVICES = Decision("answer", "Which device type do most users sign up on?", metric="signups", label="signups", unit="count", period="all users through 24 September 2026")
DEVICES_SHOWN = present(
    EngineResult("dataframe", pd.DataFrame({"device_type": ["Web", "Android", "iOS"], "users": [10466, 10363, 10336]}), "SELECT 2"),
    DEVICES,
)
GOOD = "The monthly churn rate for paid plans in April 2026 was 4.02%: 322 of the 8,013 paid subscriptions active that month ended."


class FakeLLM:
    def __init__(self, reply=None, exc=None):
        self.reply, self.exc, self.messages = reply, exc, None

    def __call__(self, messages):
        self.messages = messages
        if self.exc:
            raise self.exc
        return self.reply, 410


def test_the_model_gets_the_question_the_terms_and_the_formatted_values():
    llm = FakeLLM(GOOD)
    opening = sentence.write(CHURN.question, CHURN, CHURN_SHOWN, complete=llm)
    assert (opening.text, opening.tokens, opening.written_by) == (GOOD, 410, "llm")
    system, user = llm.messages
    assert "Write months out in full" in system["content"] and "churn_rate" in system["content"]
    assert json.loads(user["content"]) == {
        "question": CHURN.question,
        "measure": "monthly churn rate for paid plans",
        "period": "April 2026",
        "filters": ["paid plans"],
        "result": {
            "columns": ["Churn rate", "Churned subscriptions", "Active subscriptions"],
            "rows": [["4.02%", "322", "8,013"]],
            "total_rows": 1,
        },
        "shown_as": "this sentence alone",
    }


def test_a_table_comes_with_its_highest_and_lowest_rows():
    llm = FakeLLM("Most users sign up on Web, with 10,466 users, ahead of Android and iOS.")
    opening = sentence.write(DEVICES.question, DEVICES, DEVICES_SHOWN, complete=llm)
    assert opening.text.startswith("Most users sign up on Web")
    result = json.loads(llm.messages[1]["content"])["result"]
    assert (result["highest"], result["lowest"]) == (["Web", "10,466"], ["iOS", "10,336"])


@pytest.mark.parametrize(
    "reply, why",
    [
        ("The churn rate in April 2026 was 4%.", "number"),
        ("The churn rate in April 2026 was 4.02%, or 323 of 8,013 subscriptions.", "number"),
        ("The churn_rate for April 2026 was 4.02%.", "code-style"),
        ("", "empty"),
        ("The churn rate in April 2026 was 4.02%. " + "More words. " * 40, "too long"),
    ],
)
def test_a_sentence_with_a_made_up_number_or_a_code_style_name_is_replaced(reply, why, caplog):
    opening = sentence.write(CHURN.question, CHURN, CHURN_SHOWN, complete=FakeLLM(reply))
    assert opening.written_by == "fallback" and why in caplog.text
    assert opening.text == (
        "Monthly churn rate for paid plans, April 2026: 4.02% (churned subscriptions 322, active subscriptions 8,013)."
    )


def test_a_failed_call_falls_back_to_a_sentence_that_names_what_was_asked(caplog):
    opening = sentence.write(CHURN.question, CHURN, CHURN_SHOWN, complete=FakeLLM(exc=TimeoutError("slow")))
    assert (opening.written_by, opening.tokens) == ("fallback", 0)
    assert "Monthly churn rate for paid plans, April 2026: 4.02%" in opening.text and "TimeoutError" in caplog.text


def test_dates_and_the_data_end_are_allowed_and_links_are_stripped():
    span = Decision("answer", "How many months of data do we have?", label="months of data", unit="count")
    frame = pd.DataFrame({"months": [57], "first_signup": pd.to_datetime(["2022-01-01"]), "last_signup": pd.to_datetime(["2026-09-24 22:59"])})
    shown = present(EngineResult("dataframe", frame, None), span)
    reply = '"There are 57 months of data, from January 2022 to September 2026, see <https://x.example|here>."'
    opening = sentence.write(span.question, span, shown, complete=FakeLLM(reply))
    assert opening.text == "There are 57 months of data, from January 2022 to September 2026, see here."


def test_the_fallback_names_what_was_asked_even_without_the_routers_terms():
    bare = Decision("answer", "Which device type do most users sign up on?")
    shown = present(EngineResult("dataframe", pd.DataFrame({"device_type": ["Web", "Android"], "users": [10466, 10363]}), None), bare)
    assert sentence.fallback(bare.question, bare, shown) == (
        "You asked: “Which device type do most users sign up on?” By device type: Web is highest at 10,466."
    )
    one = present(EngineResult("dataframe", pd.DataFrame({"signups": [6014]}), None), bare)
    assert sentence.fallback("How many signups in 2024?", bare, one) == "You asked: “How many signups in 2024?” Signups: 6,014."
    assert sentence.fallback(DEVICES.question, DEVICES, DEVICES_SHOWN) == (
        "Signups by device type, all users through 24 September 2026: Web is highest at 10,466."
    )


def test_a_text_answer_from_the_engine_is_the_sentence_and_no_llm_is_called():
    shown = present(EngineResult("string", "Beam has no refund data.", None), Decision("answer", "q"))

    def fail(messages):
        raise AssertionError("no LLM call for a text answer")

    assert sentence.write("q", Decision("answer", "q"), shown, complete=fail) == sentence.Opening(
        "Beam has no refund data.", written_by="engine"
    )


def test_the_default_call_is_short_and_plain_text(monkeypatch):
    import litellm

    calls = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=GOOD))], usage=SimpleNamespace(total_tokens=300))

    monkeypatch.setattr(litellm, "completion", fake_completion)
    opening = sentence.write(CHURN.question, CHURN, CHURN_SHOWN)
    assert (opening.text, opening.tokens) == (GOOD, 300)
    assert calls[0]["max_tokens"] == sentence.MAX_TOKENS and calls[0]["temperature"] == 0
    assert "response_format" not in calls[0]


def test_a_number_from_the_definition_is_allowed_though_the_definition_is_not_sent():
    trials = Decision("answer", "What is the trial conversion rate?", label="trial conversion rate", definition=METRICS["trial_conversion_rate"].definition, unit="percent")
    shown = present(EngineResult("dataframe", pd.DataFrame({"trial_conversion_rate": [0.53316]}), None), trials)
    llm = FakeLLM("The trial conversion rate is 53.32% of finished 14-day trials.")
    assert sentence.write(trials.question, trials, shown, complete=llm).written_by == "llm"
    assert "definition" not in json.loads(llm.messages[1]["content"])
