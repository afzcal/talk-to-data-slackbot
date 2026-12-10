import pandas as pd
import pytest

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import METRICS, Decision
from slackbot.v2.response import charts, formatter
from slackbot.v2.response.checks import Check
from slackbot.v2.response.formatter import (
    compose,
    failure_kind,
    failure_reply,
    footer,
    format_value,
    header,
    present,
    pretty_text,
    strip_links,
)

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
CHURN_RESULT = EngineResult(
    "dataframe",
    pd.DataFrame({"churn_rate": [0.040185], "churned_subscriptions": [322], "active_subscriptions": [8013]}),
    "SELECT 1",
    source="verified query",
)
METHODS = EngineResult(
    "dataframe",
    pd.DataFrame(
        {"payment_method": ["card", "paypal", "google_pay", "apple_pay"], "revenue_usd": [185530.0, 76960.0, 57050.0, 55690.0]}
    ),
    "SELECT 2",
)
REVENUE = Decision("answer", "q", metric="revenue", label="revenue", definition=METRICS["revenue"].definition, period="2024", unit="usd", shape="table")
MONTHS_2026 = EngineResult(
    "dataframe",
    pd.DataFrame({"month": pd.date_range("2026-06-01", periods=4, freq="MS"), "revenue_usd": [98000.0, 99000.0, 101000.0, 80000.0]}),
    "SELECT 3",
)
FOOTER_2 = "_Data through 24 September 2026. Source: verified query. Reply_ `sql` _to see the query._"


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


@pytest.mark.parametrize(
    "name, text",
    [
        ("revenue_usd", "Revenue"),
        ("churn_rate", "Churn rate"),
        ("payment_method", "Payment method"),
        ("method", "Payment method"),
        ("country", "Market"),
        ("mau", "MAU"),
        ("months", "Months"),
        ("amount_usd_total", "Amount USD total"),
    ],
)
def test_column_names_become_readable_headers(name, text):
    assert header(name) == text


@pytest.mark.parametrize(
    "value, text",
    [("google_pay", "Google Pay"), ("paypal", "PayPal"), ("card", "Card"), ("iOS", "iOS"), ("US", "US"), ("India", "India")],
)
def test_category_values_are_written_for_reading(value, text):
    assert pretty_text(value) == text


def test_links_and_pings_never_leave_the_bot():
    text = "See <https://evil.example/x|the report> or https://evil.example/y and www.evil.example <!channel> <@U123> now."
    assert strip_links(text) == "See the report or and now."
    assert strip_links("Revenue was $91,632.") == "Revenue was $91,632."


def test_one_row_reads_as_a_sentence_with_each_value_in_its_own_unit():
    shown = present(CHURN_RESULT, CHURN)
    assert shown.layout == "plain"
    assert [column.header for column in shown.columns] == ["Churn rate", "Churned subscriptions", "Active subscriptions"]
    assert shown.rows == [["4.02%", "322", "8,013"]]
    assert shown.main == 0


def test_the_reply_is_the_sentence_then_the_definition_and_period_then_the_source():
    sentence = "The monthly churn rate for paid plans in April 2026 was 4.02%: 322 of 8,013 paid subscriptions ended."
    reply = compose(sentence, present(CHURN_RESULT, CHURN), CHURN, CHURN_RESULT)
    assert reply == {
        "text": f"{sentence}\n_{METRICS['churn_rate'].definition} Period: April 2026. Filters: paid plans._\n{FOOTER_2}",
        "route": "answer",
        "sql": "SELECT 1",
        "chart_path": None,
    }
    assert "churn_rate" not in reply["text"]


def test_the_footer_names_the_source_and_skips_a_missing_definition_or_filter_but_never_the_period():
    bare = Decision("answer", "q")
    assert footer(bare, EngineResult("number", 1, "SELECT 1")) == (
        "_Period: as asked._\n_Data through 24 September 2026. Source: AI-written SQL. Reply_ `sql` _to see the query._"
    )
    assert footer(bare, EngineResult("string", "x", None)) == (
        "_Period: as asked._\n_Data through 24 September 2026. Source: AI-written SQL._"
    )
    odd = Decision("answer", "q", definition="Mean of duration_minutes, see <https://x.example|docs>", period="2025")
    assert footer(odd, CHURN_RESULT).splitlines()[0] == "_Mean of duration minutes, see docs. Period: 2025._"


def test_a_period_the_router_did_not_give_is_read_from_the_sqls_bounds():
    # The reviewer's real call, 2026-12-10: revenue by plan for 2025 went out with no period line at all.
    no_period = Decision("answer", "q", metric="revenue", label="revenue", definition=METRICS["revenue"].definition, unit="usd")
    bounded = "SELECT plan, SUM(amount_usd) AS revenue_usd FROM payments WHERE payment_date >= '2025-01-01' AND payment_date < '2026-01-01' GROUP BY 1"
    by_extract = "SELECT SUM(amount_usd) AS revenue_usd FROM payments WHERE EXTRACT(YEAR FROM payment_date) = 2025"
    unbounded = "SELECT SUM(amount_usd) AS revenue_usd FROM payments"
    lines = {sql: footer(no_period, EngineResult("number", 1, sql)).splitlines()[0] for sql in (bounded, by_extract, unbounded)}
    assert lines[bounded] == lines[by_extract] == f"_{METRICS['revenue'].definition} Period: 2025._"
    assert lines[unbounded] == f"_{METRICS['revenue'].definition} Period: as asked._"
    # The router's own words come first when it gave them.
    in_words = Decision("answer", "q", period="last year", filters=("EU",))
    assert footer(in_words, EngineResult("number", 1, bounded)).splitlines()[0] == "_Period: last year. Filters: EU._"


def test_several_rows_are_a_sentence_then_a_table_with_readable_headers():
    shown = present(METHODS, REVENUE)
    assert shown.layout == "table" and shown.main == 1
    text = compose("Card payments brought in the most revenue in 2024, $185,530.", shown, REVENUE, METHODS)["text"]
    assert text.splitlines()[:7] == [
        "Card payments brought in the most revenue in 2024, $185,530.",
        "```",
        "Payment method   Revenue",
        "Card            $185,530",
        "PayPal           $76,960",
        "Google Pay       $57,050",
        "Apple Pay        $55,690",
    ]
    assert "payment_method" not in text and "revenue_usd" not in text


def test_the_routers_unit_goes_to_the_main_value_not_to_the_counts_beside_it():
    frame = pd.DataFrame({"plan": ["monthly", "annual"], "churned": [300, 22], "active": [7000, 1013], "churn": [0.0429, 0.0217]})
    shown = present(EngineResult("dataframe", frame, None), Decision("answer", "q", unit="percent", shape="table"))
    assert shown.rows == [["Monthly", "300", "7,000", "4.29%"], ["Annual", "22", "1,013", "2.17%"]]
    assert shown.main == 3
    one = present(EngineResult("dataframe", pd.DataFrame({"churned": [322], "active": [8013], "value": [0.0402]}), None), CHURN)
    assert one.rows == [["322", "8,013", "4.02%"]] and one.main == 2


def test_a_bare_number_is_laid_out_like_a_one_cell_table():
    shown = present(EngineResult("number", 91632.0, "SELECT 1"), Decision("answer", "q", metric="revenue", unit="usd"))
    assert ([column.header for column in shown.columns], shown.rows, shown.layout) == (["Revenue"], [["$91,632"]], "plain")


def test_a_single_date_is_written_as_a_day_and_a_series_as_months():
    span = pd.DataFrame({"months": [57], "first_signup": pd.to_datetime(["2022-01-01"]), "last_signup": pd.to_datetime(["2026-09-24 22:59:05"])})
    assert present(EngineResult("dataframe", span, None), Decision("answer", "q", unit="count")).rows == [
        ["57", "1 January 2022", "24 September 2026"]
    ]
    months = present(MONTHS_2026, REVENUE)
    assert [row[0] for row in months.rows] == ["June 2026", "July 2026", "August 2026", "September 2026*"]
    assert months.note == "* September 2026 has 24 days of data so far."


def test_long_tables_show_twenty_rows_and_say_so():
    frame = pd.DataFrame({"country": [f"market {i}" for i in range(57)], "users": range(57)})
    result = EngineResult("dataframe", frame, None)
    text = compose("Users by market.", present(result, Decision("answer", "q", unit="count")), Decision("answer", "q"), result)["text"]
    assert text.count("market ") == 20 and "Showing the first 20 of 57 rows." in text
    series = pd.DataFrame({"month": pd.date_range("2022-01-01", periods=56, freq="MS"), "signups": range(56)})
    result = EngineResult("dataframe", series, None)
    text = compose("Signups.", present(result, Decision("answer", "q", unit="count")), Decision("answer", "q"), result)["text"]
    assert "Showing the latest 20 of 56 rows." in text and "August 2026" in text and "January 2022" not in text


def test_a_text_answer_passes_through_without_links():
    result = EngineResult("string", "Beam has no refund data, see <https://x.example|this page>.", None)
    shown = present(result, Decision("answer", "q"))
    assert shown.text == "Beam has no refund data, see this page."
    assert compose(shown.text, shown, Decision("answer", "q"), result)["text"].splitlines()[0] == shown.text


def test_a_chart_request_plots_complete_months_and_puts_the_numbers_and_the_note_in_the_text(monkeypatch):
    calls = []

    def fake_draw(frame, title, y_label, unit):
        calls.append((frame, title, y_label, unit))
        return "/abs/exports/charts/r2v2_1.png"

    monkeypatch.setattr(charts, "draw_chart", fake_draw)
    terms = Decision(
        "answer", "q", metric="revenue", label="revenue", period="June to September 2026", unit="usd", shape="chart",
        chart_title="Monthly revenue, June to September 2026", y_label="Revenue (USD)",
    )  # fmt: skip
    shown = present(MONTHS_2026, terms)
    assert shown.layout == "chart" and len(shown.rows) == 3
    reply = compose("Monthly revenue rose from $98,000 in June 2026 to $101,000 in August 2026.", shown, terms, MONTHS_2026)
    frame, title, y_label, unit = calls[0]
    assert (title, y_label, unit) == ("Monthly revenue, June to September 2026", "Revenue (USD)", "usd")
    assert list(frame.columns) == ["Month", "Revenue"] and len(frame) == 3
    assert reply["chart_path"] == "/abs/exports/charts/r2v2_1.png"
    lines = reply["text"].splitlines()
    assert lines[0].startswith("Monthly revenue rose")
    assert lines[2:6] == ["Month         Revenue", "June 2026     $98,000", "July 2026     $99,000", "August 2026  $101,000"]
    assert (
        "Through August 2026, the last complete month. September 2026 has 24 days of data so far, so it isn't plotted."
        in lines
    )


def test_a_chart_of_categories_gets_readable_labels(monkeypatch):
    seen = []
    monkeypatch.setattr(charts, "draw_chart", lambda frame, *args: seen.append(frame) or "/abs/c.png")
    terms = Decision("answer", "q", label="revenue", unit="usd", shape="chart")
    compose("Card leads.", present(METHODS, terms), terms, METHODS)
    assert list(seen[0]["Payment method"]) == ["Card", "PayPal", "Google Pay", "Apple Pay"]


def test_a_chart_with_nothing_to_plot_falls_back(monkeypatch):
    monkeypatch.setattr(charts, "draw_chart", lambda *args: None)
    terms = Decision("answer", "q", unit="usd", shape="chart")
    one = EngineResult("dataframe", pd.DataFrame({"month": pd.to_datetime(["2026-08-01"]), "revenue": [100.0]}), None)
    assert present(one, terms).layout == "plain"
    shown = present(METHODS, terms)
    reply = compose("Card leads.", shown, terms, METHODS)
    assert reply["chart_path"] is None and "```" in reply["text"] and shown.layout == "table"


ANNUAL_2025 = [9800.0, 12900.0, 17000.0, 15100.0, 15200.0, 15600.0, 16000.0, 17300.0, 44500.0, 11500.0, 13800.0, 15700.0]
MONTHLY_2025 = [30880.0, 31220.0, 33920.0, 34390.0, 37500.0, 38130.0, 41020.0, 42620.0, 49480.0, 49640.0, 48990.0, 51820.0]
MONTHS_OF_2025 = pd.date_range("2025-01-01", periods=12, freq="MS")
BY_PLAN = Decision(
    "answer", "Plot monthly revenue by plan for 2025.", metric="revenue", label="revenue", period="2025", unit="usd",
    shape="chart", chart_title="Monthly revenue by plan, 2025", y_label="Revenue (USD)",
)  # fmt: skip


def drawn_frames(monkeypatch):
    seen = []
    monkeypatch.setattr(charts, "draw_chart", lambda frame, *args: seen.append(frame) or "/abs/c.png")
    return seen


def test_a_long_frame_is_charted_as_one_series_per_category(monkeypatch):
    # The reviewer's call: month, plan, revenue, with the plans one under the other.
    long = pd.DataFrame(
        {
            "month": MONTHS_OF_2025.repeat(2),
            "plan": ["annual", "monthly"] * 12,
            "revenue_usd": [v for pair in zip(ANNUAL_2025, MONTHLY_2025, strict=True) for v in pair],
        }
    )
    result = EngineResult("dataframe", long, "SELECT 7")
    seen = drawn_frames(monkeypatch)
    reply = compose("Monthly leads.", present(result, BY_PLAN), BY_PLAN, result)
    assert reply["chart_path"] == "/abs/c.png"
    frame = seen[0]
    assert list(frame.columns) == ["Month", "Annual", "Monthly"] and len(frame) == 12
    assert list(frame["Month"]) == list(MONTHS_OF_2025)
    assert list(frame["Annual"]) == ANNUAL_2025 and list(frame["Monthly"]) == MONTHLY_2025


def test_a_wide_frame_is_charted_with_every_series_in_the_main_unit(monkeypatch):
    wide = pd.DataFrame(
        {"month": MONTHS_OF_2025, "monthly_revenue_usd": MONTHLY_2025, "annual_revenue_usd": ANNUAL_2025, "payments": [700] * 12}
    )
    result = EngineResult("dataframe", wide, "SELECT 8")
    seen = drawn_frames(monkeypatch)
    compose("Monthly leads.", present(result, BY_PLAN), BY_PLAN, result)
    frame = seen[0]
    assert list(frame.columns) == ["Month", "Monthly revenue", "Annual revenue"]
    assert list(frame["Monthly revenue"]) == MONTHLY_2025 and list(frame["Annual revenue"]) == ANNUAL_2025


def test_without_a_y_label_the_value_axis_is_named_for_the_measure_not_a_series(monkeypatch):
    # The last real call, 2026-12-10: a route with no terms drew two lines with the axis labeled "Annual".
    long = pd.DataFrame(
        {"month": MONTHS_OF_2025.repeat(2), "plan": ["annual", "monthly"] * 12, "revenue_usd": [1.0, 2.0] * 12}
    )
    result = EngineResult("dataframe", long, "SELECT 7")
    calls = []
    monkeypatch.setattr(charts, "draw_chart", lambda *args: calls.append(args) or "/abs/c.png")
    terms = Decision("answer", "Plot monthly revenue by plan for 2025.", shape="chart")
    compose("Monthly leads.", present(result, terms), terms, result)
    frame, title, y_label, unit = calls[0]
    assert (list(frame.columns), title, y_label, unit) == (["Month", "Annual", "Monthly"], "Revenue", "Revenue", "usd")


def test_a_long_frame_draws_one_line_per_series_for_real():
    long = pd.DataFrame(
        {
            "month": MONTHS_OF_2025.repeat(2),
            "plan": ["annual", "monthly"] * 12,
            "revenue_usd": [v for pair in zip(ANNUAL_2025, MONTHLY_2025, strict=True) for v in pair],
        }
    )
    shown = present(EngineResult("dataframe", long, "SELECT 7"), BY_PLAN)
    frame = formatter._series_frame(shown)
    ax = charts.build_figure(frame, "Monthly revenue by plan, 2025", "Revenue (USD)", "usd").axes[0]
    assert [t.get_text() for t in ax.get_legend().get_texts()] == ["Annual", "Monthly"]
    assert [list(line.get_ydata()) for line in ax.lines if len(line.get_xdata()) == 12] == [ANNUAL_2025, MONTHLY_2025]


def test_a_chart_the_engine_drew_itself_is_passed_on():
    result = EngineResult("chart", "/abs/c.png", "SELECT 5")
    shown = present(result, Decision("answer", "q", chart_title="Revenue"))
    reply = compose("Here's the chart: Revenue.", shown, Decision("answer", "q"), result)
    assert reply["chart_path"] == "/abs/c.png" and reply["text"].startswith("Here's the chart: Revenue.")


def test_the_same_answer_can_be_shown_as_a_list_or_a_table():
    as_list = compose("Card leads.", present(METHODS, REVENUE, layout="list"), REVENUE, METHODS)["text"]
    assert as_list.splitlines()[1:5] == ["• *Card:* $185,530", "• *PayPal:* $76,960", "• *Google Pay:* $57,050", "• *Apple Pay:* $55,690"]
    one_list = compose("Churn was 4.02%.", present(CHURN_RESULT, CHURN, layout="list"), CHURN, CHURN_RESULT)["text"]
    assert one_list.splitlines()[1:4] == ["• *Churn rate:* 4.02%", "• *Churned subscriptions:* 322", "• *Active subscriptions:* 8,013"]
    one_table = compose("Churn was 4.02%.", present(CHURN_RESULT, CHURN, layout="table"), CHURN, CHURN_RESULT)["text"]
    assert one_table.splitlines()[1:6] == [
        "```",
        "Measure                Value",
        "Churn rate             4.02%",
        "Churned subscriptions    322",
        "Active subscriptions   8,013",
    ]
    wide = pd.DataFrame({"plan": ["monthly"], "churned": [300], "churn_rate": [0.0429]})
    result = EngineResult("dataframe", pd.concat([wide, wide]), None)
    listed = compose("s", present(result, CHURN, layout="list"), CHURN, result)["text"]
    assert "• *Monthly:* churned 300, churn rate 4.29%" in listed


def test_highlights_name_the_highest_and_lowest_rows():
    assert present(METHODS, REVENUE).highlights() == {"highest": ["Card", "$185,530"], "lowest": ["Apple Pay", "$55,690"]}
    assert present(CHURN_RESULT, CHURN).highlights() == {}


@pytest.mark.parametrize(
    "error, kind",
    [
        ("psycopg2.errors.QueryCanceled: canceling statement due to statement timeout", "limit"),
        ("EngineTimeout: no reply in 45 seconds", "limit"),
        ("litellm.RateLimitError: rate limit reached", "limit"),
        ("psycopg2.OperationalError: connection to server failed", "outage"),
        ("litellm.APIConnectionError: connection error", "outage"),
        ("EngineDied: exit code 1", "outage"),
        ('psycopg2.errors.UndefinedColumn: column "nope" does not exist', "problem"),
        (None, "problem"),
    ],
)
def test_errors_are_sorted_into_limits_outages_and_the_rest(error, kind):
    assert failure_kind(error) == kind


@pytest.mark.parametrize(
    "error, words",
    [
        ("QueryCanceled: canceling statement due to statement timeout", "hit a limit"),
        ("OperationalError: could not connect", "an outage on my side"),
        ("UndefinedColumn: nope", "wasn't a limit or an outage"),
    ],
)
def test_a_failure_says_what_was_hit_and_gives_next_steps_without_details(error, words):
    reply = failure_reply(EngineResult("error", None, "SELECT 6", error=error + " at db.internal"), [])
    assert reply["route"] == "error" and reply["sql"] == "SELECT 6" and reply["chart_path"] is None
    assert words in reply["text"] and "db.internal" not in reply["text"]
    assert 2 <= reply["text"].count("\n• ") <= 3


def test_a_result_that_fails_its_checks_says_why_in_plain_words():
    failed = [Check("rate_range", False, "detail for the engine"), Check("period", False, "more detail")]
    reply = failure_reply(CHURN_RESULT, failed)
    assert reply["route"] == "error"
    assert "a rate came out below 0% or above 100% and the query didn't cover the period you asked about" in reply["text"]
    assert "detail for the engine" not in reply["text"]
    assert formatter.CHECK_REASONS.keys() == {"not_empty", "rate_range", "period", "no_personal_columns"}


def test_months_after_the_data_ends_are_left_out_of_a_series():
    frame = pd.DataFrame({"month": pd.date_range("2026-07-01", periods=4, freq="MS"), "churn_rate": [0.04, 0.05, 0.03, 0.0]})
    shown = present(EngineResult("dataframe", frame, None), Decision("answer", "q", unit="percent"))
    assert [row[0] for row in shown.rows] == ["July 2026", "August 2026", "September 2026*"]
