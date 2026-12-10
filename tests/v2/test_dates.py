import pandas as pd

from slackbot.v2.response import dates


def test_months_and_days_are_written_out():
    assert dates.month_text(pd.Timestamp("2025-05-01")) == "May 2025"
    assert dates.day_text(pd.Timestamp("2026-09-24 22:59:05")) == "24 September 2026"
    assert dates.day_text(pd.Timestamp("2022-01-01")) == "1 January 2022"


def test_date_columns_are_read_from_timestamps_and_iso_text():
    stamps = pd.Series(pd.date_range("2026-01-01", periods=3, freq="MS", tz="UTC"))
    assert dates.as_dates(stamps).dt.tz is None
    assert list(dates.as_dates(pd.Series(["2026-01", "2026-02-01"]))) == [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-02-01")]
    assert dates.as_dates(pd.Series(["card", "paypal"])) is None
    assert dates.as_dates(pd.Series([1, 2])) is None


def test_month_starts_are_told_from_other_dates():
    assert dates.is_month_starts(pd.Series(pd.date_range("2025-01-01", periods=12, freq="MS")))
    assert not dates.is_month_starts(pd.Series(pd.date_range("2026-09-01", periods=24, freq="D")))


def test_the_partial_month_is_split_off_a_monthly_series_with_a_note():
    frame = pd.DataFrame({"month": pd.date_range("2026-06-01", periods=4, freq="MS"), "revenue_usd": [1.0, 2.0, 3.0, 4.0]})
    complete, note = dates.split_partial_month(frame)
    assert list(complete["month"]) == list(pd.date_range("2026-06-01", periods=3, freq="MS"))
    assert note == (
        "Through August 2026, the last complete month. "
        "September 2026 has 24 days of data so far, so it isn't plotted."
    )


def test_a_series_that_already_stops_at_the_last_complete_month_gets_the_note_too():
    frame = pd.DataFrame({"month": pd.date_range("2026-01-01", periods=8, freq="MS"), "revenue_usd": range(8)})
    complete, note = dates.split_partial_month(frame)
    assert complete.equals(frame) and note == dates.PARTIAL_NOTE


def test_complete_months_days_and_categories_are_left_alone():
    months = pd.DataFrame({"month": pd.date_range("2025-01-01", periods=12, freq="MS"), "revenue_usd": range(12)})
    days = pd.DataFrame({"day": pd.date_range("2026-09-01", periods=24, freq="D"), "signups": range(24)})
    methods = pd.DataFrame({"method": ["card", "paypal"], "revenue_usd": [2.0, 1.0]})
    for frame in (months, days, methods):
        complete, note = dates.split_partial_month(frame)
        assert complete.equals(frame) and note == ""
