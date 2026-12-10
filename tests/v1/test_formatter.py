import numpy as np
import pandas as pd
import pytest

from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.orchestration.router import Decision
from slackbot.v1.response import formatter
from slackbot.v1.response.checks import ERROR_TEXT
from slackbot.v1.response.formatter import (
    MAX_ROWS,
    PARTIAL_NOTE,
    format_reply,
    format_value,
)
from slackbot.v1.response.writer import Wording

REVENUE_SQL = "SELECT SUM(amount_usd) FROM payments WHERE payment_date >= '2025-05-01' AND payment_date < '2025-06-01'"
METHODS = pd.DataFrame({"method": ["card", "paypal"], "total_revenue": [185530.0, 76960.0]})


def decision(**kwargs):
    return Decision(action="answer", question=kwargs.pop("question", "q"), **kwargs)


@pytest.fixture
def writes(monkeypatch):
    """Stand-in for the writer: records what it was given and returns fixed lines."""
    calls = []

    def use(sentence="Revenue in May 2025 was {value}.", definition="Revenue is cash collected in May 2025.",
            headers=None):
        def fake_write(question, sql, value=None, text=None, table=None, columns=None, counts=None):
            calls.append({"question": question, "value": value, "text": text, "table": table, "columns": columns})
            line = sentence.replace("{value}", value) if value is not None else sentence
            return Wording(line, definition, headers)

        monkeypatch.setattr(formatter, "write", fake_write)
        return calls

    return use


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


def test_a_number_reads_as_a_sentence_then_the_definition_line(writes):
    calls = writes()
    out = format_reply(EngineResult("number", np.float64(52700.0), REVENUE_SQL),
                       decision(question="What was revenue in May 2025?", unit="usd"))
    assert out.reply == {"text": "Revenue in May 2025 was $52,700.\n_Revenue is cash collected in May 2025._",
                         "route": "answer", "sql": REVENUE_SQL, "chart_path": None}
    assert calls[0]["value"] == "$52,700"
    assert out.wording.sentence == "Revenue in May 2025 was $52,700."


def test_a_ratio_already_multiplied_by_100_in_sql_is_not_scaled_again(writes):
    calls = writes(sentence="{value}")
    format_reply(EngineResult("number", 0.85, "SELECT 100.0 * a / b FROM subscriptions"), decision(unit="percent"))
    assert calls[0]["value"] == "0.85%"


def test_a_missing_definition_gets_the_period_from_the_sql(writes):
    writes(definition="")
    text = format_reply(EngineResult("number", 52700.0, REVENUE_SQL), decision(unit="usd")).reply["text"]
    assert "_Period: May 1, 2025 to May 31, 2025." in text


def test_assumed_period_is_said_out_loud(writes):
    writes(sentence="The paid churn rate was {value}.", definition="Churn rate in August 2026.")
    text = format_reply(EngineResult("number", 0.0326, "SELECT 1"), decision(unit="percent", assumed_period="August 2026")).reply["text"]
    assert text.endswith("No period given, so I used August 2026, the latest complete month.")


def test_a_text_answer_is_rewritten_as_the_sentence(writes):
    calls = writes(sentence="Most users sign up on the web: 10,466 of them.", definition="All signups.")
    text = format_reply(EngineResult("string", "Most users sign up on Web with 10466 signups.", "SELECT ..."), decision()).reply["text"]
    assert text.startswith("Most users sign up on the web")
    assert calls[0]["text"] == "Most users sign up on Web with 10466 signups."


def test_a_table_has_a_sentence_then_readable_headers_and_formatted_cells(writes):
    calls = writes(sentence="In 2024, card brought in the most.", definition="Cash collected in 2024.",
                   headers=["Payment method", "Revenue"])
    text = format_reply(EngineResult("dataframe", METHODS, "SELECT ..."), decision(output="table", unit="usd")).reply["text"]
    lines = text.splitlines()
    assert lines[0] == "In 2024, card brought in the most."
    assert lines[1] == "```"
    assert "Payment method" in lines[2] and "Revenue" in lines[2]
    assert "$185,530" in text and "total_revenue" not in text
    assert calls[0]["columns"] == ["method", "total_revenue"]


def test_table_without_writer_headers_gets_prettified_ones(writes):
    writes(sentence="Card leads.", headers=None)
    text = format_reply(EngineResult("dataframe", METHODS, "SELECT ..."), decision(output="table", unit="usd")).reply["text"]
    assert "Method" in text and "Total revenue" in text and "total_revenue" not in text


def test_tables_write_months_out_and_rates_as_percentages(writes):
    writes(sentence="Churn was highest for monthly plans.")
    df = pd.DataFrame({"month": pd.to_datetime(["2026-04-01", "2026-05-01"]), "churn_rate": [0.0402, 0.0436]})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table", unit="percent")).reply["text"]
    assert "April 2026" in text and "4.02%" in text and "4.36%" in text


def test_long_tables_are_capped(writes):
    writes(sentence="Monthly revenue.")
    df = pd.DataFrame({"month": pd.date_range("2022-01-01", periods=MAX_ROWS + 5, freq="MS"), "revenue": [10.5] * (MAX_ROWS + 5)})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table")).reply["text"]
    assert f"first {MAX_ROWS} of {MAX_ROWS + 5} rows" in text


def test_a_table_with_september_2026_says_it_is_partial(writes):
    writes(sentence="Signups by month.")
    df = pd.DataFrame({"month": pd.to_datetime(["2026-08-01", "2026-09-01"]), "signups": [700, 500]})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table", unit="count")).reply["text"]
    assert "September 2026 has 24 days of data so far." in text


def test_a_chart_plots_through_the_last_complete_month_and_says_why(writes, monkeypatch):
    drawn = []
    monkeypatch.setattr(formatter, "draw_chart", lambda df, title, unit: drawn.append(df) or "/abs/c.png")
    calls = writes(sentence="Monthly revenue in 2026 rose from $40 to $47.", definition="Cash collected each month.")
    df = pd.DataFrame({"month": pd.date_range("2026-01-01", periods=9, freq="MS"), "revenue": [40.0 + i for i in range(9)]})
    out = format_reply(EngineResult("dataframe", df, "SELECT 3"),
                       decision(output="chart", unit="usd", title="Monthly revenue, 2026"))
    assert out.reply["chart_path"] == "/abs/c.png"
    assert drawn[0]["month"].max() == pd.Timestamp("2026-08-01")
    assert "September 2026" not in calls[0]["table"]
    text = out.reply["text"]
    assert text.startswith("Monthly revenue in 2026 rose")
    assert "August 2026" in text and "$47" in text
    assert text.endswith(PARTIAL_NOTE)
    assert PARTIAL_NOTE == ("Through August 2026, the last complete month. "
                            "September 2026 has 24 days of data so far, so it isn't plotted.")


def test_a_chart_of_complete_months_has_no_partial_note(writes, monkeypatch):
    monkeypatch.setattr(formatter, "draw_chart", lambda df, title, unit: "/abs/c.png")
    writes(sentence="Revenue peaked in September 2025.")
    df = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=12, freq="MS"), "revenue": range(12)})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="chart", unit="usd")).reply["text"]
    assert "isn't plotted" not in text


def test_a_chart_that_cant_be_drawn_falls_back_to_the_table(writes, monkeypatch):
    def fail(df, title, unit):
        raise formatter.ChartError("no numbers")

    monkeypatch.setattr(formatter, "draw_chart", fail)
    writes(sentence="Countries.")
    out = format_reply(EngineResult("dataframe", pd.DataFrame({"country": ["US"], "note": ["x"]}), None), decision(output="chart"))
    assert out.reply["chart_path"] is None
    assert "```" in out.reply["text"]


def test_the_list_shape_gives_one_bullet_per_row(writes):
    writes(sentence="Card leads.", headers=["Payment method", "Revenue"])
    text = format_reply(EngineResult("dataframe", METHODS, None), decision(output="table", unit="usd"), shape="list").reply["text"]
    assert "• card: $185,530" in text and "```" not in text


def test_stored_wording_is_reused_without_the_writer(monkeypatch):
    monkeypatch.setattr(formatter, "write", lambda *a, **k: (_ for _ in ()).throw(AssertionError("writer called")))
    wording = Wording("Card leads.", "Cash collected in 2024.", ["Payment method", "Revenue"])
    out = format_reply(EngineResult("dataframe", METHODS, None), decision(output="table", unit="usd"), wording=wording)
    assert out.reply["text"].startswith("Card leads.")


def test_problems_from_the_output_checks_replace_the_answer(writes):
    calls = writes()
    out = format_reply(EngineResult("error", None, None, error="RuntimeError"))
    assert out.reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}
    assert out.wording is None
    user_rows = pd.DataFrame({"user_id": [1, 2]})
    assert format_reply(EngineResult("dataframe", user_rows, "SELECT user_id")).reply["route"] == "refuse"
    assert calls == []


def test_a_breakdown_is_ranked_by_value_with_labels_left_aligned(writes):
    writes(sentence="Card leads.", headers=["Payment method", "Revenue"])
    df = pd.DataFrame({"method": ["apple_pay", "card", "paypal"], "revenue": [55690.0, 185530.0, 76960.0]})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table", unit="usd")).reply["text"]
    rows = text.split("```")[1].strip("\n").splitlines()
    assert rows[0].startswith("Payment method")
    assert [r.split()[0] for r in rows[1:]] == ["card", "paypal", "apple_pay"]
    assert rows[1].startswith("card ")


YEARLY = {
    "date_trunc": pd.DataFrame({"year": pd.to_datetime(["2024-01-01", "2025-01-01", "2026-01-01"]),
                                "revenue": [3_000_000.0, 3_500_000.0, 2_600_000.0]}),
    "extract": pd.DataFrame({"year": [2024.0, 2025.0, 2026.0], "revenue": [3_000_000.0, 3_500_000.0, 2_600_000.0]}),
}


@pytest.mark.parametrize("shape", list(YEARLY))
def test_yearly_rows_are_labeled_as_years_and_2026_is_called_partial(writes, shape):
    calls = writes(sentence="Revenue was highest in 2025.")
    text = format_reply(EngineResult("dataframe", YEARLY[shape], "SELECT 1"), decision(output="table", unit="usd")).reply["text"]
    for year in ("2024", "2025", "2026"):
        assert f"\n{year} " in text
    assert "January" not in text and "$2,024" not in text and "2,024" not in text
    assert "January" not in calls[0]["table"] and "2,024" not in calls[0]["table"]
    assert text.endswith("2026 is partial: data runs through September 24.")


def test_complete_years_have_no_partial_note(writes):
    writes(sentence="Revenue grew.")
    df = YEARLY["extract"][YEARLY["extract"]["year"] < 2026]
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table", unit="usd")).reply["text"]
    assert "partial" not in text


def test_a_chart_of_years_keeps_2026_and_says_it_is_partial(writes, monkeypatch):
    drawn = []
    monkeypatch.setattr(formatter, "draw_chart", lambda df, title, unit: drawn.append(df) or "/abs/c.png")
    writes(sentence="Revenue was highest in 2025.")
    text = format_reply(EngineResult("dataframe", YEARLY["date_trunc"], None), decision(output="chart", unit="usd")).reply["text"]
    assert len(drawn[0]) == 3
    assert text.endswith("2026 is partial: data runs through September 24.")


def test_a_numeric_month_column_is_a_month_name_not_an_amount(writes):
    writes(sentence="Revenue by month.")
    df = pd.DataFrame({"month": [7.0, 8.0], "revenue": [47_000.0, 48_000.0]})
    text = format_reply(EngineResult("dataframe", df, None), decision(output="table", unit="usd")).reply["text"]
    assert "\nJuly " in text and "\nAugust " in text
    assert "$7" not in text


@pytest.fixture
def writes_counts(monkeypatch):
    calls = []

    def fake_write(question, sql, value=None, text=None, table=None, columns=None, counts=None):
        calls.append(counts)
        calculation = f"{counts[0]:,} of {counts[1]:,}. Bottom and top described." if counts else ""
        return Wording(f"It was {value}.", "The definition.", None, calculation)

    monkeypatch.setattr(formatter, "write", fake_write)
    return calls


@pytest.mark.parametrize(
    "rows",
    [
        pd.DataFrame({"numerator": [27], "denominator": [4561]}),
        pd.DataFrame({"ended": [27], "active": [4561], "churn_rate": [27 / 4561]}),
    ],
)
def test_a_rate_shows_its_top_and_bottom_counts_in_place_of_the_definition(writes_counts, rows):
    result = EngineResult("number", 27 / 4561, "SELECT ...", rows=rows)
    text = format_reply(result, decision(unit="percent")).reply["text"]
    assert writes_counts == [(27, 4561)]
    assert text == "It was 0.59%.\n_27 of 4,561. Bottom and top described._"


def test_answers_that_are_not_rates_keep_the_definition_line(writes_counts):
    rows = pd.DataFrame({"revenue": [52700.0], "payments": [5270]})
    text = format_reply(EngineResult("number", 52700.0, "SELECT ...", rows=rows), decision(unit="usd")).reply["text"]
    assert writes_counts == [None]
    assert text.endswith("_The definition._")


def test_a_rate_without_counts_in_its_rows_keeps_the_definition_line(writes_counts):
    rows = pd.DataFrame({"share": [0.2002]})
    text = format_reply(EngineResult("number", 0.2002, "SELECT ...", rows=rows), decision(unit="percent")).reply["text"]
    assert writes_counts == [None]
    assert text.endswith("_The definition._")


def test_months_after_the_data_ends_are_left_out_and_september_is_called_partial(writes):
    calls = writes(sentence="Churn rose.", definition="Churn by month in 2026.")
    months = pd.date_range("2026-01-01", "2026-12-01", freq="MS", tz="UTC")
    rates = [0.02] * 9 + [0.0115, 0.004, 0.0]
    df = pd.DataFrame({"month": months, "churn_rate": rates})
    text = format_reply(EngineResult("dataframe", df, "SELECT ..."), decision(output="table", unit="percent")).reply["text"]
    assert "September 2026" in text
    assert "October 2026" not in text and "December 2026" not in text
    assert "September 2026 has 24 days of data so far." in text
    assert "October" not in calls[0]["table"]


@pytest.mark.parametrize(
    "rows, value",
    [
        (pd.DataFrame({"numerator": [27], "denominator": [4561]}), 1 - 27 / 4561),
        (pd.DataFrame({"year": [2025], "ended": [0], "active": [4561]}), 0.0),
    ],
)
def test_counts_that_dont_give_the_answers_rate_are_left_out(writes_counts, rows, value):
    text = format_reply(EngineResult("number", value, "SELECT ...", rows=rows), decision(unit="percent")).reply["text"]
    assert writes_counts == [None]
    assert text.endswith("_The definition._")


def test_a_failed_writer_call_keeps_the_counts_and_the_period_from_the_sql():
    sql = "SELECT COUNT(*) AS numerator FROM subscriptions WHERE end_date >= '2025-03-01' AND end_date < '2025-04-01'"
    rows = pd.DataFrame({"numerator": [27], "denominator": [4561]})
    text = format_reply(EngineResult("number", 27 / 4561, sql, rows=rows), decision(unit="percent")).reply["text"]
    assert text.endswith("_27 of 4,561. Period: March 1, 2025 to March 31, 2025. "
                         "Ask me for the SQL to see exactly what was counted._")
