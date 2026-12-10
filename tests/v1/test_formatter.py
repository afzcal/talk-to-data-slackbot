import numpy as np
import pandas as pd
import pytest

from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.orchestration.router import Decision
from slackbot.v1.response import formatter
from slackbot.v1.response.formatter import (
    ERROR_TEXT,
    MAX_ROWS,
    format_reply,
    format_value,
)


def decision(**kwargs):
    return Decision(action="answer", question="q", **kwargs)


def test_number_reply_without_a_unit_uses_thousands_separators():
    reply = format_reply(EngineResult(kind="number", value=np.int64(8123), sql="SELECT 1"))
    assert reply == {"text": "8,123", "route": "answer", "sql": "SELECT 1", "chart_path": None}


@pytest.mark.parametrize(
    "value, unit, text",
    [
        (6014, "count", "6,014"),
        (6014.0, "count", "6,014"),
        (91632.0, "usd", "$91,632"),
        (1234.5, "usd", "$1,234.50"),
        (-50.0, "usd", "-$50"),
        (0.2002, "percent", "20.02%"),
        (0.03257, "percent", "3.26%"),
        (12.43, "percent", "12.43%"),
        (7.456, "minutes", "7.5 minutes"),
        (1500.0, "none", "1,500"),
        (123456.789, "none", "123,456.79"),
        (0.12345, "none", "0.1235"),
    ],
)
def test_format_value_rounds_in_python_by_unit(value, unit, text):
    assert format_value(value, unit) == text


def test_a_ratio_already_multiplied_by_100_in_sql_is_not_scaled_again():
    result = EngineResult(kind="number", value=0.85, sql="SELECT 100.0 * a / b FROM subscriptions")
    assert format_reply(result, decision(unit="percent"))["text"] == "0.85%"


def test_string_reply_is_passed_through():
    reply = format_reply(EngineResult(kind="string", value="Web, with 41% of signups.", sql="SELECT 2"), decision())
    assert reply["text"] == "Web, with 41% of signups."
    assert reply["route"] == "answer"


def test_assumed_period_is_said_out_loud():
    reply = format_reply(EngineResult("number", 0.0326, "SELECT 1"), decision(unit="percent", assumed_period="August 2026"))
    assert reply["text"] == "3.26%\n_No period given, so I used August 2026, the latest complete month._"


def test_table_reply_is_a_code_block_capped_at_max_rows_with_dates_as_months():
    df = pd.DataFrame({"month": pd.date_range("2024-01-01", periods=MAX_ROWS + 5, freq="MS"),
                       "revenue": [10.5] * (MAX_ROWS + 5)})
    text = format_reply(EngineResult(kind="dataframe", value=df, sql=None), decision(output="table", unit="usd"))["text"]
    assert text.startswith("```\n") and "```" in text[4:]
    assert f"first {MAX_ROWS} of {MAX_ROWS + 5} rows" in text
    assert "Jan 2024" in text and "2024-01-01" not in text
    assert text.count("10.50") == MAX_ROWS


def test_table_rates_become_percentages_and_counts_get_separators():
    df = pd.DataFrame({"plan": ["monthly", "annual"], "churn_rate": [0.0312, 0.0101], "active": [10234.0, 5120.0]})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table", unit="percent"))["text"]
    assert "3.12%" in text and "1.01%" in text
    assert "10,234" in text


def test_chart_output_draws_a_chart_with_the_title_and_a_table_twin(monkeypatch):
    drawn = []
    monkeypatch.setattr(formatter, "draw_chart", lambda df, title, unit: drawn.append((title, unit)) or "/abs/c.png")
    df = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=2, freq="MS"), "revenue": [1.0, 2.0]})
    reply = format_reply(EngineResult("dataframe", df, "SELECT 3"), decision(output="chart", unit="usd", title="Monthly revenue, 2025"))
    assert drawn == [("Monthly revenue, 2025", "usd")]
    assert reply["chart_path"] == "/abs/c.png"
    assert reply["text"].startswith("*Monthly revenue, 2025*\n```")
    assert reply["sql"] == "SELECT 3"


def test_chart_that_cant_be_drawn_falls_back_to_the_table(monkeypatch):
    def fail(df, title, unit):
        raise formatter.ChartError("no numbers")

    monkeypatch.setattr(formatter, "draw_chart", fail)
    df = pd.DataFrame({"country": ["US"], "note": ["x"]})
    reply = format_reply(EngineResult("dataframe", df, None), decision(output="chart"))
    assert reply["chart_path"] is None
    assert reply["text"].startswith("```")


def test_a_chart_pandasai_drew_itself_is_passed_on():
    reply = format_reply(EngineResult("chart", "/abs/c.png", "SELECT 3", chart_path="/abs/c.png"), decision(output="chart"))
    assert reply["chart_path"] == "/abs/c.png"
    assert reply["text"]


def test_error_reply():
    reply = format_reply(EngineResult(kind="error", value=None, sql=None, error="RuntimeError"))
    assert reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}
