import json

import pandas as pd

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.response import calculation
from slackbot.v2.response.formatter import present

SQL = (
    "SELECT CAST(COUNT(*) FILTER (WHERE s.end_date >= '2026-07-01' AND s.end_date < '2026-08-01') AS NUMERIC) / COUNT(*) "
    "AS churn_rate, COUNT(*) FILTER (WHERE s.end_date >= '2026-07-01' AND s.end_date < '2026-08-01') AS churned, "
    "COUNT(*) AS active FROM subscriptions s JOIN users u ON u.user_id = s.user_id WHERE s.plan IN ('monthly', 'annual') "
    "AND u.signup_date >= '2024-01-01' AND u.signup_date < '2025-01-01' AND s.start_date < '2026-08-01' "
    "AND (s.end_date IS NULL OR s.end_date >= '2026-07-01')"
)


def shown_for(frame, unit="percent"):
    return present(EngineResult("dataframe", frame, SQL), Decision("answer", "q", unit=unit))


def churn_frame():
    return pd.DataFrame({"churn_rate": [11 / 1772], "churned": [11], "active": [1772]})


def test_a_rates_line_says_what_the_top_and_bottom_counted_from_the_query():
    seen = []

    def complete(messages):
        seen.append(messages)
        return json.dumps(
            {
                "bottom": "the paid subscriptions of users who signed up in 2024 that were active at some point in July 2026",
                "top": "the ones that ended in July 2026",
            }
        ), 50

    line = calculation.write(SQL, shown_for(churn_frame()), complete=complete)
    assert line == (
        "11 of 1,772. 1,772 is the paid subscriptions of users who signed up in 2024 that were active at some point "
        "in July 2026, and 11 is the ones that ended in July 2026."
    )
    assert SQL in seen[0][1]["content"] and "churned" in seen[0][1]["content"]


def test_without_a_usable_description_the_line_names_the_counts_columns():
    line = calculation.write(SQL, shown_for(churn_frame()), complete=lambda messages: ('{"bottom": "x_y", "top": "1999 ends"}', 0))
    assert line == "11 of 1,772: churned out of active."


def test_answers_that_are_not_one_rate_with_its_two_counts_get_no_line():
    def fail(messages):
        raise AssertionError("no call")

    revenue = pd.DataFrame({"revenue_usd": [91632.0]})
    assert calculation.write(SQL, shown_for(revenue, "usd"), complete=fail) == ""
    unrelated = pd.DataFrame({"churn_rate": [0.04], "churned": [11], "active": [1772]})
    assert calculation.write(SQL, shown_for(unrelated), complete=fail) == ""
    series = pd.DataFrame({"month": pd.to_datetime(["2025-01-01", "2025-02-01"]), "churn_rate": [0.5, 0.5], "a": [1, 1], "b": [2, 2]})
    assert calculation.write(SQL, shown_for(series), complete=fail) == ""
