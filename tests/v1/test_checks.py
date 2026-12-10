import pandas as pd
import pytest

from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.response.checks import (
    EMPTY_TEXT,
    ERROR_TEXT,
    check,
    fallback_definition,
)


def test_an_error_says_it_failed_and_suggests_rewording():
    problem = check(EngineResult("error", None, None, error="RuntimeError"))
    assert (problem.route, problem.text) == ("error", ERROR_TEXT)
    assert "rewording" in ERROR_TEXT


@pytest.mark.parametrize("value", [None, float("nan"), "", pd.DataFrame({"a": []})])
def test_an_empty_answer_says_no_data_was_found(value):
    kind = "dataframe" if isinstance(value, pd.DataFrame) else "number"
    problem = check(EngineResult(kind, value, "SELECT 1"))
    assert (problem.route, problem.text) == ("answer", EMPTY_TEXT)
    assert EMPTY_TEXT.startswith("None found")


@pytest.mark.parametrize("column", ["user_id", "USER_ID", "subscription_id", "id"])
def test_user_level_rows_are_refused(column):
    df = pd.DataFrame({column: [1, 2], "country": ["EU", "EU"]})
    problem = check(EngineResult("dataframe", df, "SELECT ..."))
    assert problem.route == "refuse"
    assert "counts" in problem.text


def test_good_answers_pass():
    assert check(EngineResult("number", 0, "SELECT 0")) is None
    assert check(EngineResult("dataframe", pd.DataFrame({"country": ["EU"], "users": [5]}), "SELECT ...")) is None
    assert check(EngineResult("chart", "/abs/c.png", None, chart_path="/abs/c.png")) is None


def test_fallback_definition_reads_the_period_from_the_sql():
    sql = "SELECT SUM(amount_usd) FROM payments WHERE payment_date >= '2025-05-01' AND payment_date < '2025-06-01'"
    assert fallback_definition(sql) == "Period: May 1, 2025 to May 31, 2025. Ask me for the SQL to see exactly what was counted."


def test_fallback_definition_without_dates_covers_all_the_data():
    assert fallback_definition("SELECT COUNT(*) FROM users").startswith("Period: all the data, January 1, 2022 to September 24, 2026.")
