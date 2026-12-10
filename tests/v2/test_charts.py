import pandas as pd
import pytest

from slackbot.v2.response.charts import build_figure, draw_chart

MONTHS_2025 = pd.DataFrame(
    {
        "month": pd.date_range("2025-01-01", periods=12, freq="MS"),
        "revenue_usd": [40690, 43040, 50920, 49490, 52700, 53730, 57020, 59920, 93980, 61140, 62790, 67520],
    }
)
METHODS = pd.DataFrame(
    {"method": ["paypal", "card", "apple_pay", "google_pay"], "revenue": [76960.0, 185530.0, 55690.0, 57050.0]}
)


def ticks(axis):
    return [label.get_text() for label in axis.get_ticklabels()]


def test_a_monthly_series_is_a_line_with_month_names_and_dollar_ticks():
    fig = build_figure(MONTHS_2025, "Monthly revenue, 2025", "Revenue (USD)", "usd")
    ax = fig.axes[0]
    assert ax.get_title(loc="left") == "Monthly revenue, 2025"
    assert ax.get_xlabel() == "Month (2025)"
    assert ax.get_ylabel() == "Revenue (USD)"
    assert ticks(ax.xaxis) == ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    assert ax.yaxis.get_major_formatter()(40000, 0) == "$40,000"
    assert len(ax.lines) >= 1
    assert ax.get_legend() is None


def test_the_line_is_labeled_only_at_its_end():
    ax = build_figure(MONTHS_2025, "Monthly revenue, 2025", "Revenue (USD)", "usd").axes[0]
    assert [t.get_text() for t in ax.texts] == ["$67,520"]


def test_months_across_years_carry_the_year():
    frame = pd.DataFrame({"month": pd.date_range("2024-11-01", periods=4, freq="MS"), "signups": [700, 650, 690, 720]})
    ax = build_figure(frame, "Monthly signups", "Signups (users)", "count").axes[0]
    assert ax.get_xlabel() == "Month"
    assert ticks(ax.xaxis) == ["Nov\n2024", "Dec", "Jan\n2025", "Feb"]
    assert ax.yaxis.get_major_formatter()(1500, 0) == "1,500"


def test_month_strings_and_time_zones_are_read_as_months():
    as_text = pd.DataFrame({"month": ["2026-01", "2026-02", "2026-03"], "churn_rate": [0.039, 0.041, 0.040]})
    assert ticks(build_figure(as_text, "Churn", "Churn rate (%)", "percent").axes[0].xaxis) == ["Jan", "Feb", "Mar"]
    with_tz = pd.DataFrame(
        {"month": pd.date_range("2026-01-01", periods=3, freq="MS", tz="UTC"), "churn_rate": [0.039, 0.041, 0.040]}
    )
    ax = build_figure(with_tz, "Churn", "Churn rate (%)", "percent").axes[0]
    assert ticks(ax.xaxis) == ["Jan", "Feb", "Mar"]
    assert ax.yaxis.get_major_formatter()(0.04, 0) == "4.0%"
    assert [t.get_text() for t in ax.texts] == ["4.00%"]


def test_categories_are_bars_sorted_by_value_with_labels_at_the_tips():
    ax = build_figure(METHODS, "Revenue by payment method, 2024", "Revenue (USD)", "usd").axes[0]
    assert ticks(ax.xaxis) == ["card", "paypal", "google_pay", "apple_pay"]
    assert ax.get_xlabel() == "Method"
    assert [t.get_text() for t in ax.texts] == ["$185,530", "$76,960", "$57,050", "$55,690"]
    assert ax.get_ylim()[0] == 0
    assert {round(p.get_width(), 2) for p in ax.patches} == {0.6}


def test_a_long_category_list_turns_horizontal():
    frame = pd.DataFrame({"country": [f"market {i}" for i in range(9)], "users": list(range(100, 1000, 100))})
    ax = build_figure(frame, "Users by market", "Users", "count").axes[0]
    assert ticks(ax.yaxis)[0] == "market 8"
    assert ax.xaxis.get_major_formatter()(2500, 0) == "2,500"


def test_draw_chart_writes_a_png(tmp_path):
    path = draw_chart(MONTHS_2025, "Monthly revenue, 2025", "Revenue (USD)", "usd", directory=tmp_path)
    assert path.startswith(str(tmp_path)) and path.endswith(".png")
    with open(path, "rb") as png:
        assert png.read(8) == b"\x89PNG\r\n\x1a\n"


@pytest.mark.parametrize(
    "frame",
    [
        pd.DataFrame({"month": ["2026-08-01"], "revenue": [100.0]}),
        pd.DataFrame({"label": ["a", "b"]}),
        pd.DataFrame(),
    ],
)
def test_no_chart_for_one_point_or_no_numbers(frame, tmp_path):
    assert draw_chart(frame, "t", "y", "usd", directory=tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_drawing_raises_no_library_warnings(recwarn, tmp_path):
    draw_chart(MONTHS_2025, "Monthly revenue, 2025", "Revenue (USD)", "usd", directory=tmp_path)
    draw_chart(METHODS, "Revenue by payment method, 2024", "Revenue (USD)", "usd", directory=tmp_path)
    assert [str(w.message) for w in recwarn] == []


@pytest.mark.parametrize(
    "frame, unit",
    [
        (MONTHS_2025, "usd"),
        (pd.DataFrame({"month": pd.date_range("2026-01-01", periods=3, freq="MS"), "churn_rate": [0.039, 0.041, 0.040]}), "percent"),
        (pd.DataFrame({"month": pd.date_range("2026-01-01", periods=3, freq="MS"), "signups": [68000, 68400, 68900]}), "count"),
    ],
)
def test_the_value_axis_of_a_line_starts_at_zero(frame, unit):
    ax = build_figure(frame, "t", "y", unit).axes[0]
    low, high = ax.get_ylim()
    assert low == 0 and high > frame.iloc[:, 1].max()


def test_a_line_with_negative_values_keeps_zero_in_view():
    frame = pd.DataFrame({"month": pd.date_range("2026-01-01", periods=3, freq="MS"), "change": [-0.05, -0.02, -0.01]})
    low, high = build_figure(frame, "t", "y", "other").axes[0].get_ylim()
    assert low < -0.05 and high == 0


def test_days_are_labeled_as_days_not_months():
    frame = pd.DataFrame({"day": pd.date_range("2026-09-01", periods=5, freq="D"), "signups": [30, 28, 35, 31, 29]})
    ax = build_figure(frame, "Daily signups", "Signups", "count").axes[0]
    assert ticks(ax.xaxis) == ["1 Sep", "2 Sep", "3 Sep", "4 Sep", "5 Sep"]
    assert ax.get_xlabel() == "Day (2026)"


BY_PLAN_2025 = pd.DataFrame(
    {
        "Month": pd.date_range("2025-01-01", periods=12, freq="MS"),
        "Annual": [9800, 12900, 17000, 15100, 15200, 15600, 16000, 17300, 44500, 11500, 13800, 15700],
        "Monthly": [30880, 31220, 33920, 34390, 37500, 38130, 41020, 42620, 49480, 49640, 48990, 51820],
    }
)


def test_two_series_get_a_line_each_and_a_legend():
    ax = build_figure(BY_PLAN_2025, "Monthly revenue by plan, 2025", "Revenue (USD)", "usd").axes[0]
    lines = [line for line in ax.lines if len(line.get_xdata()) == 12]
    assert [list(line.get_ydata()) for line in lines] == [list(BY_PLAN_2025["Annual"]), list(BY_PLAN_2025["Monthly"])]
    assert len({line.get_color() for line in lines}) == 2
    assert [t.get_text() for t in ax.get_legend().get_texts()] == ["Annual", "Monthly"]
    assert ticks(ax.xaxis)[0] == "Jan" and ax.get_xlabel() == "Month (2025)"
    assert ax.get_ylim()[0] == 0 and ax.get_ylim()[1] > 51820


def test_more_series_than_colors_or_several_series_over_categories_get_no_chart(tmp_path):
    five = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=3, freq="MS"), **{f"s{i}": [1, 2, 3] for i in range(5)}})
    by_category = pd.DataFrame({"country": ["US", "EU", "India"], "Monthly": [5, 4, 3], "Annual": [2, 1, 1]})
    assert draw_chart(five, "t", "y", "count", directory=tmp_path) is None
    assert draw_chart(by_category, "t", "y", "count", directory=tmp_path) is None
    assert list(tmp_path.iterdir()) == []
