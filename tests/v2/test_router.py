import json
from types import SimpleNamespace

import pytest

from slackbot.v2.analysis_engine.verified import by_id, load_verified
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
        label="monthly churn rate for paid plans",
        definition=router.METRICS["churn_rate"].definition,
        period="May 2026",
        filters=("paid plans",),
        unit="percent",
        shape="number",
        verified_id="churn_rate_2026_05",
    )
    state = decision.state()
    assert (state.metric, state.definition, state.period) == ("churn_rate", router.METRICS["churn_rate"].definition, "May 2026")
    assert (state.filters, state.unit, state.shape) == (("paid plans",), "percent", "number")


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
    assert json.loads(user["content"]) == {
        "thread_state": APRIL.to_prompt(),
        "pending_question": None,
        "message": "And in May?",
    }


def test_without_thread_state_the_prompt_says_so():
    llm = FakeLLM({"action": "answer", "question": "q"})
    route("How many users signed up in 2024?", complete=llm)
    assert json.loads(llm.messages[1]["content"])["thread_state"] is None


@pytest.mark.parametrize("llm", [FakeLLM("not json"), FakeLLM(exc=TimeoutError("slow")), FakeLLM(["a", "list"])])
def test_a_broken_router_falls_back_to_answering_the_question_as_asked(llm, caplog):
    decision = route("Which device type do most users sign up on?", complete=llm)
    assert decision == Decision(action="answer", question="Which device type do most users sign up on?")
    assert "Router failed" in caplog.text


def test_a_broken_router_keeps_what_the_thread_settled_for_a_follow_up():
    decision = route("And in May?", APRIL, complete=FakeLLM(exc=TimeoutError("slow")))
    assert (decision.action, decision.question, decision.metric) == ("answer", "And in May?", "churn_rate")
    assert (decision.definition, decision.filters, decision.unit) == (APRIL.definition, ("paid plans",), "percent")
    assert decision.period == ""


@pytest.mark.parametrize(
    "reply",
    [
        'Here is the routing:\n```json\n{"action": "answer", "metric": "revenue", "unit": "usd"}\n```',
        '{"action": " Answer ", "metric": "revenue", "unit": "usd"}',
        '{"action": "respond", "metric": "revenue", "unit": "usd"}',
        '{"metric": "revenue", "unit": "usd"}',
    ],
)
def test_loose_replies_still_parse(reply):
    decision = route("What was revenue in March 2026?", complete=FakeLLM(reply))
    assert (decision.action, decision.metric, decision.unit, decision.label) == ("answer", "revenue", "usd", "revenue")


@pytest.mark.parametrize(
    "data, action",
    [
        ({"action": "clarify", "reply": "Which metric?"}, "ask"),
        ({"action": "Ask", "reply": "Which metric?"}, "ask"),
        ({"action": "decline", "reply": "I can't share that."}, "refuse"),
        ({"action": "maybe", "reply": "Which metric?"}, "ask"),
    ],
)
def test_action_names_are_read_loosely(data, action):
    decision = route("How are we doing?", complete=FakeLLM(data))
    assert (decision.action, decision.text) == (action, data["reply"])


def test_unknown_units_and_shapes_are_cleaned_and_filters_given_as_text_are_split():
    llm = FakeLLM({"action": "answer", "metric": "revenue", "unit": "dollars", "shape": "pie", "filters": "paid plans; EU"})
    decision = route("q", complete=llm)
    assert (decision.unit, decision.shape, decision.filters) == ("other", "number", ("paid plans", "EU"))


@pytest.mark.parametrize(
    "typed, reply",
    [
        # The reviewer's real call, 2026-12-10: the model's own clarifying question under "question", and nothing else.
        ("Plot monthly revenue by plan for 2025.", {"question": "What do you mean by 'plan' for monthly revenue?"}),
        # Two real router replies (a probe of the router alone, 2026-12-10), under an action the prompt doesn't name.
        (
            "Plot monthly revenue by plan for 2025.",
            {"action": "question", "question": "What do you mean by 'plan' for monthly revenue? Do you want revenue broken down by free, monthly, and annual plans, or only paid plans, or something else?"},
        ),
        (
            "Which users churn more, monthly or annual?",
            {"action": "question", "question": "What is the monthly churn rate for monthly paid subscriptions and for annual paid subscriptions in August 2026 (latest complete month)?"},
        ),
        ("How is engagement?", {"action": "answer", "question": "What is engagement?", "unit": "count"}),
    ],
)  # fmt: skip
def test_a_route_with_neither_a_metric_nor_a_period_answers_the_message_as_typed(typed, reply):
    # Neither the model's words (once its clarifying question) nor a generic "say more" for a question that named
    # its metric and period: the message goes on as typed, as when the router fails.
    decision = route(typed, complete=lambda messages: (json.dumps(reply), 800))
    assert decision == Decision("answer", typed, shape=router._shape(typed, None), tokens=800)


def test_a_route_with_neither_a_metric_nor_a_period_keeps_the_thread_terms_and_asks_only_with_a_reply():
    follow_up = route("And by plan?", APRIL, complete=FakeLLM({"action": "question", "question": "By plan?"}))
    assert (follow_up.action, follow_up.question, follow_up.metric, follow_up.filters) == ("answer", "And by plan?", "churn_rate", ("paid plans",))
    with_reply = route("q", complete=FakeLLM({"action": "answer", "reply": "Which metric do you mean?"}))
    assert (with_reply.action, with_reply.text) == ("ask", "Which metric do you mean?")
    assert route("q", complete=FakeLLM({"action": "ask"})).text == router.ASK_TEXT


def test_a_metric_or_a_period_is_enough_to_answer_and_a_verified_match_brings_both():
    assert route("q", complete=FakeLLM({"action": "answer", "metric": "revenue"})).action == "answer"
    assert route("q", complete=FakeLLM({"action": "answer", "period": "2025"})).action == "answer"
    assert route("How many users signed up in 2024?", complete=FakeLLM({"action": "answer"})).action == "answer"


def test_a_chart_word_in_the_typed_message_gives_a_chart_whatever_the_model_says():
    # The reviewer's real call, 2026-12-10: someone who typed "Plot" got a 20-row table.
    llm = FakeLLM({"action": "answer", "metric": "revenue", "period": "2025", "shape": "table"})
    assert route("Plot monthly revenue by plan for 2025.", complete=llm).shape == "chart"
    assert route("Can you graph signups by month in 2025?", complete=FakeLLM({"action": "answer", "metric": "signups"})).shape == "chart"
    assert route("Monthly revenue by plan for 2025", complete=llm).shape == "table"
    broken = route("Chart monthly revenue for 2025", complete=FakeLLM(exc=TimeoutError("slow")))
    assert (broken.action, broken.shape) == ("answer", "chart")
    followed_up = route("visualize it by plan instead", APRIL, complete=FakeLLM(exc=TimeoutError("slow")))
    assert followed_up.shape == "chart"


def test_the_period_comes_in_words_with_its_bounds():
    llm = FakeLLM(
        {"action": "answer", "metric": "revenue", "period": "April 2026", "period_start": "2026-04-01", "period_end": "2026-05-01"}
    )
    decision = route("What was revenue in April 2026?", complete=llm)
    assert (decision.period, decision.period_start, decision.period_end) == ("April 2026", "2026-04-01", "2026-05-01")
    loose = route("q", complete=FakeLLM({"action": "answer", "period": "2024", "period_start": "January 2024", "period_end": 2025}))
    assert (loose.period_start, loose.period_end) == ("", "")


def test_a_near_miss_gets_no_verified_id_even_when_the_model_names_one():
    # The owner's test, 2026-12-10: a question asking for one total got the verified breakdown the router model named.
    assert by_id("signups_by_country_2025").question == "How many users signed up in each market in 2025?"
    llm = FakeLLM({"action": "answer", "metric": "signups", "period": "2025", "unit": "count", "verified_id": "signups_by_country_2025"})
    decision = route("How many users signed up in 2025?", complete=llm)
    assert (decision.action, decision.question, decision.verified_id) == ("answer", "How many users signed up in 2025?", "")
    assert (decision.metric, decision.period, decision.unit) == ("signups", "2025", "count")


def test_the_exact_wording_of_a_verified_question_matches_whatever_its_case_and_punctuation():
    asked = FakeLLM({"action": "answer", "metric": "signups"})
    assert route("how many users signed up in 2024", complete=asked).verified_id == "signups_2024"
    assert route("HOW MANY USERS SIGNED UP, IN EACH MARKET, IN 2025?!", complete=asked).verified_id == "signups_by_country_2025"


def test_the_exact_wording_matches_even_when_the_router_rephrases_the_question():
    # Real check, 2026-12-10: the model rewrote a question already worded like a verified one, and named no metric or period.
    llm = FakeLLM({"action": "answer", "question": "What is the revenue by plan for 2025?", "unit": "usd", "shape": "table"})
    decision = route("How much revenue did each plan bring in during 2025?", complete=llm)
    assert (decision.verified_id, decision.metric, decision.period) == ("revenue_by_plan_2025", "revenue", "2025")


def test_a_follow_up_rewritten_word_for_word_into_a_verified_question_matches():
    llm = FakeLLM({"action": "answer", "question": "What was the monthly churn rate for paid plans in May 2026?", "metric": "churn_rate"})
    assert route("And in May?", APRIL, complete=llm).verified_id == "churn_rate_2026_05"


def test_the_prompt_neither_lists_the_verified_questions_nor_asks_for_an_id():
    assert "verified_id" not in router.SYSTEM_PROMPT
    assert not any(item.question in router.SYSTEM_PROMPT for item in load_verified())


def test_a_verified_match_takes_its_metric_from_the_verified_question():
    # Real run, 2026-12-10: the model named the metric after the id ("signups_by_device"), which has no definition.
    llm = FakeLLM({"action": "answer", "metric": "signups_by_device", "unit": "count"})
    decision = route("Which device type do most users sign up on?", complete=llm)
    assert (decision.metric, decision.label, decision.definition) == ("signups", "signups", router.METRICS["signups"].definition)
    assert decision.period == "all users through 24 September 2026"
    stated = FakeLLM({"action": "answer", "period": "2024", "period_start": "2024-01-01"})
    assert route("How many users signed up in 2024?", complete=stated).period == "2024"


def test_a_verified_match_keeps_its_own_period_whatever_the_router_defaults_to():
    # The reviewer's real call, 2026-12-10: the router gave this verified question, which covers every finished
    # trial, its no-date default. The period check then failed the verified query, and August alone was answered.
    august = {"period": "August 2026 (latest complete month)", "period_start": "2026-08-01", "period_end": "2026-09-01"}
    llm = FakeLLM({"action": "answer", "metric": "trial_conversion_rate", "unit": "percent"} | august)
    decision = route("What is the trial conversion rate?", complete=llm)
    assert decision.verified_id == "trial_conversion_rate"
    assert decision.period == by_id("trial_conversion_rate").period == "trials whose 14 days ended by 24 September 2026"
    assert (decision.period_start, decision.period_end) == ("", "")
    unverified = route("What was the trial conversion rate last month?", complete=llm)
    assert (unverified.verified_id, unverified.period, unverified.period_start) == ("", august["period"], "2026-08-01")


def test_every_verified_question_has_a_listed_metric():
    assert {item.metric for item in load_verified()} <= set(router.METRICS)


def test_the_bots_pending_clarifying_question_goes_into_the_prompt():
    llm = FakeLLM({"action": "answer", "metric": "revenue"})
    route("revenue, last three months", None, complete=llm, pending="Do you mean revenue or churn rate?")
    assert json.loads(llm.messages[1]["content"])["pending_question"] == "Do you mean revenue or churn rate?"
    assert "pending_question" in router.SYSTEM_PROMPT


def test_a_request_to_show_the_last_answer_differently_is_a_reformat():
    decision = route("can you make that easier to read", APRIL, complete=FakeLLM({"action": "reformat", "layout": "list"}))
    assert (decision.action, decision.layout) == ("reformat", "list")
    assert route("prettier please", APRIL, complete=FakeLLM({"action": "reformat", "layout": "fancy"})).layout == "any"


def test_the_router_reports_its_tokens():
    decision = route("q", complete=lambda messages: ('{"action": "answer"}', 812))
    assert decision.tokens == 812
    assert route("q", complete=FakeLLM({"action": "answer"})).tokens == 0


def test_definitions_are_in_plain_words_without_column_names():
    for name, metric in router.METRICS.items():
        assert metric.label and metric.definition.endswith("."), name
        assert not any(word in metric.definition for word in ("_", "amount", "end date", "start date")), name
    for metric in ("revenue", "signups", "churn_rate", "average_session_length", "trials_started", "user_share"):
        assert metric in router.METRICS


def test_an_answer_without_a_question_keeps_the_original():
    decision = route("How many users signed up in 2024?", complete=FakeLLM({"action": "answer"}))
    assert decision.question == "How many users signed up in 2024?"


def test_the_default_llm_call_asks_for_json_at_temperature_zero(monkeypatch):
    import litellm

    calls = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        message = SimpleNamespace(content='{"action": "ask", "reply": "Which metric?"}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=SimpleNamespace(total_tokens=900))

    monkeypatch.setattr(litellm, "completion", fake_completion)
    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    decision = route("How are we doing?")
    assert (decision.text, decision.tokens) == ("Which metric?", 900)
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


def test_a_listed_metric_takes_its_label_and_definition_from_the_list():
    llm = FakeLLM({"action": "answer", "metric": "churn_rate", "label": "churn", "definition": "Something else."})
    decision = route("What was churn in April 2026?", complete=llm)
    assert decision.definition == router.METRICS["churn_rate"].definition
    assert decision.label == "monthly churn rate for paid plans"
    assert router.METRICS["churn_rate"].definition in router.SYSTEM_PROMPT


def test_the_routers_own_label_and_definition_are_used_for_an_unlisted_metric():
    llm = FakeLLM(
        {"action": "answer", "metric": "listen_share", "label": "share of sessions spent listening", "definition": "Listening sessions over all sessions."}
    )
    decision = route("q", complete=llm)
    assert (decision.label, decision.definition) == ("share of sessions spent listening", "Listening sessions over all sessions.")
    assert route("q", complete=FakeLLM({"action": "answer", "metric": "listen_share"})).label == "listen share"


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


def test_dates_that_pick_who_counts_are_filters_not_the_period():
    prompt = " ".join(router.SYSTEM_PROMPT.split())
    assert "Dates that pick who counts" in prompt
    assert '"signed up in 2024"' in prompt
    assert "The period is when the measure is taken" in prompt


def test_a_signup_year_stays_a_filter_beside_the_measured_month():
    reply = json.dumps(
        {
            "action": "answer",
            "metric": "churn_rate",
            "period": "July 2026",
            "period_start": "2026-07-01",
            "period_end": "2026-08-01",
            "filters": ["paid plans", "signed up in 2024"],
            "unit": "percent",
        }
    )
    decision = route("What was July 2026 churn for users who signed up in 2024?", complete=lambda messages: reply)
    assert (decision.period, decision.period_start, decision.period_end) == ("July 2026", "2026-07-01", "2026-08-01")
    assert decision.filters == ("paid plans", "signed up in 2024")


def test_the_prompt_names_the_only_four_actions_and_asks_every_answer_for_its_metric_and_period():
    prompt = " ".join(router.SYSTEM_PROMPT.split())
    assert 'Set "action" to exactly one of these four' in prompt
    assert 'An "answer" always gives "metric" and "period"' in prompt


def test_summaries_over_users_are_answered_and_only_rows_about_users_are_refused():
    prompt = " ".join(router.SYSTEM_PROMPT.split())
    assert "individual users' data" not in prompt
    assert "Summaries over users are fine" in prompt
    assert "counts, averages, medians, percentiles, and quartiles" in prompt
    assert "rows about named or listed users" in prompt


def _reply(**terms):
    return lambda messages: json.dumps({"action": "answer"} | terms)


@pytest.mark.parametrize(
    ("question", "terms"),
    [
        ("How many trials started in 2024?", {"metric": "trials_started", "period": "2024", "period_start": "2024-01-01", "period_end": "2025-01-01"}),
        (
            "What was the trial conversion rate in the first half of 2026?",
            {"metric": "trial_conversion_rate", "period": "January to June 2026", "period_start": "2026-01-01", "period_end": "2026-07-01"},
        ),
        ("How many trials were canceled in 2025?", {"metric": "canceled_trials", "table": "trials", "period": "2025", "period_start": "2025-01-01", "period_end": "2026-01-01"}),
    ],
)
def test_a_period_before_its_tables_data_starts_gets_the_data_start_sentence(question, terms):
    decision = route(question, complete=_reply(**terms))
    assert (decision.action, decision.text) == ("refuse", "Trials data starts in August 2026.")


def test_a_period_that_reaches_the_data_is_answered():
    terms = {"metric": "trials_started", "period": "August 2026", "period_start": "2026-08-01", "period_end": "2026-09-01"}
    assert route("How many trials started in August 2026?", complete=_reply(**terms)).action == "answer"
    terms = {"metric": "signups", "period": "2021", "period_start": "2021-01-01", "period_end": "2022-01-01"}
    assert route("How many users signed up in 2021?", complete=_reply(**terms)).text == "Users data starts in January 2022."
    assert 'A period before a table\'s data starts is still "answer"' in " ".join(router.SYSTEM_PROMPT.split())


def test_the_prompt_reads_a_per_user_total_for_a_period_without_asking():
    prompt = " ".join(router.SYSTEM_PROMPT.split())
    assert "A total per user for a period is what each user did in that period" in prompt
