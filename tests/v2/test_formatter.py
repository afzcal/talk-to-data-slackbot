import pandas as pd
import pytest

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.response import charts
from slackbot.v2.response.formatter import format_reply, format_value


def decision(**terms):
    return Decision("answer", "q", **terms)


@pytest.mark.parametrize(
    "value, unit, text",
    [
        (0.0402, "percent", "4.02%"),
        (4.02, "percent", "4.02%"),
        (91632.0, "usd", "$91,632"),
        (12.5, "usd", "$12.50"),
        (6014, "count", "6,014"),
        (7.25, "count", "7.25"),
        (12.345, "minutes", "12.3 minutes"),
        (123456.0, "other", "123,456"),
        (0.04101, "other", "0.0410"),
        (12.3456, "other", "12.35"),
    ],
)
def test_values_are_formatted_by_unit(value, unit, text):
    assert format_value(value, unit) == text


def test_a_number_reply_shows_the_value_and_its_terms():
    terms = decision(metric="churn_rate", period="April 2026", filters=("paid plans",), unit="percent")
    reply = format_reply(EngineResult("number", 0.0402, "SELECT 1"), terms)
    assert reply == {
        "text": "*4.02%*\n_churn_rate · April 2026 · paid plans_",
        "route": "answer",
        "sql": "SELECT 1",
        "chart_path": None,
    }


def test_without_settled_terms_the_reply_is_just_the_value():
    assert format_reply(EngineResult("number", 7420, None), Decision("answer", "q"))["text"] == "*7,420*"


def test_strings_pass_through_with_their_terms():
    reply = format_reply(EngineResult("string", "Web", "SELECT 2"), decision(metric="signups", period="all users"))
    assert reply["text"] == "Web\n_signups · all users_"


def test_tables_format_the_main_value_by_unit_and_months_by_name():
    frame = pd.DataFrame({"month": pd.to_datetime(["2025-01-01", "2025-02-01"]), "revenue": [40690.0, 43040.0]})
    reply = format_reply(EngineResult("dataframe", frame, "SELECT 3"), decision(metric="revenue", unit="usd", shape="table"))
    assert reply["text"].startswith("```") and reply["text"].endswith("_revenue_")
    assert "Jan 2025" in reply["text"] and "$40,690" in reply["text"]


def test_ratio_columns_show_as_percentages_and_counts_stay_counts():
    frame = pd.DataFrame(
        {"plan": ["monthly", "annual"], "churned": [300, 22], "active": [7000, 1013], "churn_rate": [0.0429, 0.0217]}
    )
    text = format_reply(EngineResult("dataframe", frame, None), decision(unit="percent", shape="table"))["text"]
    assert "4.29%" in text and "2.17%" in text
    assert "7,000" in text and "1,013" in text


def test_a_one_cell_table_reads_as_a_number():
    frame = pd.DataFrame({"total_revenue": [91632.0]})
    assert format_reply(EngineResult("dataframe", frame, None), decision(unit="usd"))["text"] == "*$91,632*"
    counts = pd.DataFrame({"signups": pd.Series([6014], dtype="int64")})
    assert format_reply(EngineResult("dataframe", counts, None), decision(unit="count"))["text"] == "*6,014*"


def test_a_chart_request_draws_the_chart(monkeypatch):
    calls = []

    def fake_draw(frame, title, y_label, unit):
        calls.append((title, y_label, unit))
        return "/abs/exports/charts/r2v2_1.png"

    monkeypatch.setattr(charts, "draw_chart", fake_draw)
    frame = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=12, freq="MS"), "revenue": range(12)})
    terms = decision(
        metric="revenue", period="2025", unit="usd", shape="chart", chart_title="Monthly revenue, 2025", y_label="Revenue (USD)"
    )
    reply = format_reply(EngineResult("dataframe", frame, "SELECT 4"), terms)
    assert calls == [("Monthly revenue, 2025", "Revenue (USD)", "usd")]
    assert reply == {
        "text": "*Monthly revenue, 2025*\n_revenue · 2025_",
        "route": "answer",
        "sql": "SELECT 4",
        "chart_path": "/abs/exports/charts/r2v2_1.png",
    }


def test_a_chart_with_nothing_to_plot_falls_back_to_a_table(monkeypatch):
    monkeypatch.setattr(charts, "draw_chart", lambda *args: None)
    frame = pd.DataFrame({"month": ["2026-08-01"], "revenue": [100.0]})
    reply = format_reply(EngineResult("dataframe", frame, None), decision(unit="usd", shape="chart"))
    assert reply["chart_path"] is None
    assert reply["text"].startswith("```")


def test_a_chart_pandasai_drew_itself_is_passed_on():
    reply = format_reply(EngineResult("chart", "/abs/c.png", "SELECT 5"), decision(chart_title="Revenue"))
    assert (reply["chart_path"], reply["text"]) == ("/abs/c.png", "*Revenue*")


def test_errors_say_so_without_the_details():
    result = EngineResult("error", None, "SELECT 6", error="RuntimeError: secret host db.internal")
    reply = format_reply(result, decision(metric="revenue"))
    assert reply["route"] == "error"
    assert "db.internal" not in reply["text"]
    assert reply["sql"] == "SELECT 6"
    assert reply["chart_path"] is None
