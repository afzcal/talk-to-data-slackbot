import pandas as pd
import pytest
import sqlglot
from pandasai.helpers.sql_sanitizer import is_sql_query_safe

from slackbot.v2.analysis_engine.verified import (
    by_id,
    examples_for,
    load_verified,
    match,
    mismatches,
)

VERIFIED = load_verified()


def test_there_are_15_to_30_with_unique_ids_and_the_four_seeds():
    ids = [v.id for v in VERIFIED]
    assert 15 <= len(ids) <= 30
    assert len(set(ids)) == len(ids)
    for seed in ("trial_conversion_rate", "revenue_by_plan_2025", "churn_rate_2026_06", "churn_rate_month_start_2026_06"):
        assert seed in ids


@pytest.mark.parametrize("item", VERIFIED, ids=lambda v: v.id)
def test_each_sql_follows_the_rules_and_passes_pandasais_safety_check(item):
    sql = item.sql.upper()
    assert "TO_CHAR" not in sql and "--" not in sql and "<=" not in sql and "ROUND(" not in sql
    if "/" in sql:
        assert "AS NUMERIC" in sql
    assert is_sql_query_safe(item.sql, "postgres")
    sqlglot.parse_one(item.sql, read="postgres")
    assert item.question and item.metric and item.period and item.expected


def test_by_id_and_examples_for_a_metric():
    assert by_id("signups_2024").question == "How many users signed up in 2024?"
    assert by_id("nope") is None
    churn = examples_for("churn_rate")
    assert 1 <= len(churn) <= 2 and all(v.metric == "churn_rate" for v in churn)
    assert examples_for("no_such_metric") == []


def test_mismatches_compare_rows_with_a_small_tolerance_and_dates_by_day():
    item = by_id("monthly_revenue_2025")
    frame = pd.DataFrame(
        {"month": pd.to_datetime([row["month"] for row in item.expected]), "revenue_usd": [r["revenue_usd"] for r in item.expected]}
    )
    assert mismatches(frame, item.expected) == []
    frame.loc[3, "revenue_usd"] += 10
    assert mismatches(frame, item.expected) == ["row 4, revenue_usd: got 49500, expected 49490"]
    assert mismatches(frame.head(2), item.expected) == ["got 2 rows, expected 12"]


def test_ratios_match_to_four_decimals():
    expected = [{"churn_rate": 0.040185, "churned_subscriptions": 322}]
    assert mismatches(pd.DataFrame({"churn_rate": [322 / 8013], "churned_subscriptions": [322]}), expected) == []
    assert mismatches(pd.DataFrame({"churn_rate": [0.0410], "churned_subscriptions": [322]}), expected)


def test_a_question_worded_exactly_like_a_verified_one_matches_it():
    assert match("what was the monthly churn rate for paid plans in May 2026").id == "churn_rate_2026_05"
    assert match("  How many users signed up in 2024?? ").id == "signups_2024"
    assert match("What was the monthly churn rate for paid plans in March 2026?") is None
    assert match("") is None
