import pandas as pd
import pytest

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.response import checks

APRIL = Decision(
    "answer", "What was churn in April 2026?", metric="churn_rate", unit="percent", period="April 2026",
    period_start="2026-04-01", period_end="2026-05-01",
)  # fmt: skip
CHURN_SQL = "SELECT 1 FROM subscriptions WHERE end_date >= '2026-04-01' AND end_date < '2026-05-01'"


def frame_result(data, sql=CHURN_SQL):
    return EngineResult("dataframe", pd.DataFrame(data), sql)


def names(result, decision=APRIL):
    return [check.name for check in checks.run(result, decision) if not check.ok]


def test_a_good_answer_passes_every_check():
    result = frame_result({"churn_rate": [0.040185], "churned_subscriptions": [322], "active_subscriptions": [8013]})
    outcome = checks.run(result, APRIL)
    assert [check.name for check in outcome] == ["not_empty", "rate_range", "period", "no_personal_columns"]
    assert all(check.ok for check in outcome)
    assert checks.feedback(outcome) == ""


@pytest.mark.parametrize(
    "result",
    [
        frame_result({"churn_rate": []}),
        frame_result({"revenue_usd": [None]}),
        EngineResult("number", float("nan"), CHURN_SQL),
        EngineResult("number", None, CHURN_SQL),
        EngineResult("string", "  ", CHURN_SQL),
    ],
)
def test_an_empty_result_fails(result):
    assert "not_empty" in names(result)


def test_a_count_of_zero_is_not_empty():
    assert names(frame_result({"trials_started": [0]}), Decision("answer", "q", unit="count")) == []


@pytest.mark.parametrize("value", [4.02, 1.5, -0.1])
def test_a_rate_outside_zero_to_one_fails_and_says_how_to_fix_it(value):
    outcome = checks.run(frame_result({"churn_rate": [value]}), APRIL)
    assert [check.name for check in outcome if not check.ok] == ["rate_range"]
    assert "ratio between 0 and 1" in checks.feedback(outcome)


def test_counts_are_not_mistaken_for_rates_when_the_router_guessed_percent():
    # Real run, 2026-12-10: "Which device type do most users sign up on?" came with unit percent; the verified
    # query returns counts per device, and the check read 10,466 users as a rate.
    devices = frame_result({"device_type": ["Web", "Android", "iOS"], "users": [10466, 10363, 10336]}, sql="SELECT 1")
    no_period = Decision("answer", "q", metric="user_share", unit="percent")
    assert names(devices, no_period) == []
    assert names(frame_result({"signups": [6014]}, sql="SELECT 1"), no_period) == []
    assert names(EngineResult("number", 6014, None), no_period) == []
    wrong_share = frame_result({"device_type": ["Web", "iOS"], "users": [10466, 10336], "user_share": [3488.67, 3445.33]}, sql="SELECT 1")
    assert names(wrong_share, no_period) == ["rate_range"]
    assert names(frame_result({"value": [4.02]}, sql="SELECT 1"), no_period) == ["rate_range"]


def test_rates_are_checked_on_every_row_but_only_for_percent_answers():
    by_plan = frame_result({"plan": ["monthly", "annual"], "churned": [300, 22], "churn_rate": [0.0429, 2.17]})
    assert names(by_plan) == ["rate_range"]
    revenue = Decision("answer", "q", unit="usd", period_start="2026-04-01")
    assert names(frame_result({"revenue_usd": [91632.0]}), revenue) == []
    assert names(EngineResult("number", 0.0402, CHURN_SQL)) == []
    assert names(EngineResult("number", 4.02, CHURN_SQL)) == ["rate_range"]


def test_the_sql_must_mention_the_start_of_the_period():
    wrong_month = frame_result({"churn_rate": [0.04]}, sql=CHURN_SQL.replace("2026-04-01", "2026-03-01"))
    outcome = checks.run(wrong_month, APRIL)
    assert [check.name for check in outcome if not check.ok] == ["period"]
    assert "2026-04-01" in checks.feedback(outcome) and "2026-05-01" in checks.feedback(outcome)


def test_the_period_check_reads_the_sqls_bounds_however_they_are_written():
    # The review, 2026-12-10: correct SQL with EXTRACT(YEAR ...) failed the old substring test, and SQL with only
    # the start bound passed it.
    year = Decision("answer", "q", metric="signups", unit="count", period="2024", period_start="2024-01-01", period_end="2025-01-01")
    extract = frame_result({"signups": [6014]}, sql="SELECT COUNT(*) AS signups FROM users WHERE EXTRACT(YEAR FROM signup_date) = 2024")
    assert names(extract, year) == []
    start_only = frame_result({"signups": [9000]}, sql="SELECT COUNT(*) AS signups FROM users WHERE signup_date >= '2024-01-01'")
    outcome = checks.run(start_only, year)
    assert [check.name for check in outcome if not check.ok] == ["period"]
    assert "Bound it from '2024-01-01' and before '2025-01-01'" in checks.feedback(outcome)


def test_the_period_check_is_skipped_without_bounds_or_sql():
    no_bounds = Decision("answer", "q", unit="percent", period="all users through 24 September 2026")
    assert names(frame_result({"share_of_users": [0.2]}, sql="SELECT 1 FROM users"), no_bounds) == []
    assert names(EngineResult("number", 0.04, None)) == []


@pytest.mark.parametrize("column", ["user_id", "subscription_id", "id", "email", "user_email", "phone_number", "ID"])
def test_id_and_contact_columns_fail(column):
    result = frame_result({column: [1, 2], "revenue_usd": [10.0, 12.0]})
    outcome = checks.run(result, Decision("answer", "q", unit="usd"))
    assert [check.name for check in outcome if not check.ok] == ["no_personal_columns"]
    assert column in checks.feedback(outcome)


@pytest.mark.parametrize("column", ["payment_method", "device_type", "paid_subscriptions", "plan", "country", "valid_trials"])
def test_ordinary_columns_pass(column):
    assert names(frame_result({column: ["a", "b"], "users": [1, 2]}), Decision("answer", "q", unit="count")) == []


def test_several_failures_are_all_fed_back():
    result = frame_result({"user_id": [1], "churn_rate": [40.2]}, sql="SELECT 1")
    assert names(result) == ["rate_range", "period", "no_personal_columns"]
    assert checks.feedback(checks.run(result, APRIL)).count("\n") == 2
