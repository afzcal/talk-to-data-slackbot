from pathlib import Path

import pandas as pd
import pytest

from slackbot.v1.response import charts
from slackbot.v1.response.charts import ChartError, build_figure, draw_chart

MONTHS_2025 = pd.DataFrame(
    {"month": pd.date_range("2025-01-01", periods=12, freq="MS"), "revenue": [40650.0 + 4000 * i for i in range(12)]}
)


def labels(fig, axis="x"):
    fig.canvas.draw()
    ax = fig.axes[0]
    ticks = ax.get_xticklabels() if axis == "x" else ax.get_yticklabels()
    return [t.get_text() for t in ticks if t.get_text()]


def test_monthly_line_has_title_month_names_units_and_separators():
    fig = build_figure(MONTHS_2025, "Monthly revenue, 2025", "usd")
    ax = fig.axes[0]
    assert ax.get_title(loc="left") == "Monthly revenue, 2025"
    assert labels(fig)[:3] == ["Jan", "Feb", "Mar"]
    assert ax.get_xlabel() == "Month (2025)"
    assert ax.get_ylabel() == "Revenue (USD)"
    assert any("," in label for label in labels(fig, "y"))
    assert ax.get_ylim()[0] == 0
    assert ax.get_legend() is None


def test_month_strings_and_multiple_years_get_month_and_year_labels():
    df = pd.DataFrame({"month": ["2025-07", "2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01"],
                       "signups": [650, 700, 3056, 690, 680, 700, 720]})
    fig = build_figure(df, "Monthly signups", "count")
    assert labels(fig)[0] == "Jul 2025"
    assert fig.axes[0].get_ylabel() == "Signups (count)"


def test_partial_september_2026_gets_a_caveat_on_the_chart():
    df = pd.DataFrame({"month": pd.date_range("2026-01-01", periods=9, freq="MS"), "revenue": range(9)})
    fig = build_figure(df, "Monthly revenue, 2026", "usd")
    assert any("September 2026 is partial" in t.get_text() for t in fig.texts)


def test_percent_axis_for_rates():
    df = pd.DataFrame({"month": pd.date_range("2026-01-01", periods=3, freq="MS"), "churn_rate": [0.031, 0.029, 0.035]})
    fig = build_figure(df, "Monthly paid churn rate", "percent")
    assert all(label.endswith("%") for label in labels(fig, "y"))
    assert fig.axes[0].get_ylabel() == "Churn rate (%)"


def test_categories_become_sorted_horizontal_bars_with_values_at_the_tips():
    df = pd.DataFrame({"method": ["paypal", "card", "apple_pay", "google_pay"],
                       "total_revenue": [76960.0, 185530.0, 55690.0, 57050.0]})
    fig = build_figure(df, "Revenue by payment method, 2024", "usd")
    ax = fig.axes[0]
    assert labels(fig, "y") == ["card", "paypal", "google_pay", "apple_pay"]
    assert ax.get_xlabel() == "Total revenue (USD)"
    assert ax.get_ylabel() == "Method"
    assert "$185,530" in [t.get_text() for t in ax.texts]


def test_several_series_get_a_legend_in_a_fixed_color_order():
    df = pd.DataFrame({"month": list(pd.date_range("2025-01-01", periods=3, freq="MS")) * 2,
                       "plan": ["monthly"] * 3 + ["annual"] * 3, "revenue": [1, 2, 3, 4, 5, 6]})
    fig = build_figure(df, "Monthly revenue by plan, 2025", "usd")
    legend = fig.axes[0].get_legend()
    assert [t.get_text() for t in legend.get_texts()] == ["annual", "monthly"]


def test_wide_tables_are_melted_into_series():
    df = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=3, freq="MS"), "card": [1, 2, 3], "paypal": [3, 2, 1]})
    legend = build_figure(df, "Revenue by method", "usd").axes[0].get_legend()
    assert [t.get_text() for t in legend.get_texts()] == ["Card", "Paypal"]


@pytest.mark.parametrize(
    "df",
    [
        pd.DataFrame({"country": ["US", "EU"]}),
        pd.DataFrame({"month": pd.date_range("2025-01-01", periods=9, freq="MS"), "series": list("abcdefghi"), "v": range(9)}),
        pd.DataFrame({"month": [], "revenue": []}),
        pd.DataFrame({"month": pd.date_range("2025-01-01", periods=3, freq="MS"), "revenue": [float("nan")] * 3}),
        pd.DataFrame({"country": ["US", "EU"], "revenue": [float("nan")] * 2}),
    ],
)
def test_data_that_doesnt_make_a_chart_raises(df):
    with pytest.raises(ChartError):
        build_figure(df, "x", "none")


def test_draw_chart_saves_a_png_under_exports(tmp_path, monkeypatch):
    monkeypatch.setattr(charts, "CHART_DIR", tmp_path)
    path = draw_chart(MONTHS_2025, "Monthly revenue, 2025", "usd")
    assert Path(path).parent == tmp_path
    assert Path(path).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_split_partial_month_drops_september_2026_from_monthly_rows():
    df = pd.DataFrame({"month": ["2026-07", "2026-08", "2026-09"], "revenue": [1.0, 2.0, 3.0]})
    kept, had_partial = charts.split_partial_month(df)
    assert had_partial
    assert kept["month"].max() == pd.Timestamp("2026-08-01")
    assert charts.split_partial_month(MONTHS_2025)[1] is False
    only_partial = pd.DataFrame({"month": pd.to_datetime(["2026-09-01"]), "revenue": [3.0]})
    assert len(charts.split_partial_month(only_partial)[0]) == 1


@pytest.mark.parametrize(
    "column, unit, label",
    [("revenue_usd", "usd", "Revenue (USD)"), ("churn_rate_pct", "percent", "Churn rate (%)"),
     ("avg_minutes", "minutes", "Avg (minutes)"), ("signups", "count", "Signups (count)")],
)
def test_axis_labels_dont_repeat_the_unit(column, unit, label):
    assert charts.axis_label(column, unit) == label


YEARS_TRUNC = pd.DataFrame({"year": pd.to_datetime(["2024-01-01", "2025-01-01", "2026-01-01"]),
                            "revenue": [3_000_000.0, 3_500_000.0, 2_600_000.0]})
YEARS_EXTRACT = pd.DataFrame({"year": [2024.0, 2025.0, 2026.0], "revenue": [3_000_000.0, 3_500_000.0, 2_600_000.0]})


@pytest.mark.parametrize("df", [YEARS_TRUNC, YEARS_EXTRACT], ids=["date_trunc", "extract"])
def test_yearly_rows_are_a_timeline_of_years_with_a_partial_2026_caveat(df):
    fig = build_figure(df, "Revenue by year", "usd")
    assert fig.axes[0].get_xlabel() == "Year"
    assert labels(fig) == ["2024", "2025", "2026"]
    assert [t.get_text() for t in fig.texts] == ["2026 is partial: data runs through September 24."]


def test_yearly_rows_are_not_split_like_months():
    kept, had_partial = charts.split_partial_month(YEARS_TRUNC)
    assert (len(kept), had_partial) == (3, False)
    assert charts.partial_year(YEARS_TRUNC) and charts.partial_year(YEARS_EXTRACT)
    assert not charts.partial_year(YEARS_EXTRACT[YEARS_EXTRACT["year"] < 2026])
    assert not charts.partial_year(MONTHS_2025)
