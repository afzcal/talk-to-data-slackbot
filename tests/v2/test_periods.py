import pytest

from slackbot.v2.analysis_engine.verified import by_id
from slackbot.v2.response.periods import covers, described

YEAR = ("2024-01-01", "2025-01-01")
MARCH = ("2024-03-01", "2024-04-01")


@pytest.mark.parametrize(
    "where",
    [
        "signup_date >= '2024-01-01' AND signup_date < '2025-01-01'",
        "EXTRACT(YEAR FROM signup_date) = 2024",
        "extract(year from signup_date) = 2024",
        "DATE_PART('year', signup_date) = 2024",
        "CAST(EXTRACT(YEAR FROM signup_date) AS INT) = 2024",
        "DATE_TRUNC('year', signup_date) = DATE '2024-01-01'",
        "DATE_TRUNC('month', signup_date) BETWEEN '2024-01-01' AND '2024-12-01'",
        "signup_date::date BETWEEN '2024-01-01' AND '2024-12-31'",
        "DATE(signup_date) > '2023-12-31' AND DATE(signup_date) <= '2024-12-31'",
        "signup_date >= DATE '2024-01-01' AND signup_date < TIMESTAMP '2025-01-01 00:00:00'",
        "signup_date >= '2024-01-01'::date AND signup_date < CAST('2025-01-01' AS DATE)",
        "'2024-01-01' <= signup_date AND '2025-01-01' > signup_date",
        "signup_date >= '2024-01-01' AND signup_date <= '2024-12-31 23:59:59'",
        "signup_date >= DATE '2024-01-01' AND signup_date < DATE '2024-01-01' + INTERVAL '1 year'",
        "signup_date >= DATE '2025-01-01' - INTERVAL '12 months' AND signup_date < '2025-01-01'",
        "country = 'EU'\n  AND signup_date >= '2024-01-01'\n  AND signup_date < '2025-01-01'",
    ],
)
def test_a_year_bounded_in_any_of_these_ways_covers_it(where):
    assert covers(f"SELECT COUNT(*) AS signups FROM users WHERE {where}", *YEAR)


@pytest.mark.parametrize(
    "where",
    [
        "signup_date >= '2024-03-01' AND signup_date < '2024-04-01'",
        "EXTRACT(YEAR FROM signup_date) = 2024 AND EXTRACT(MONTH FROM signup_date) = 3",
        "(EXTRACT(MONTH FROM signup_date) = 3) AND (country = 'EU' AND EXTRACT(YEAR FROM signup_date) = 2024)",
        "DATE_TRUNC('month', signup_date) = '2024-03-01'",
        "DATE_TRUNC('month', signup_date)::date = '2024-03-01'",
        "signup_date::date BETWEEN '2024-03-01' AND '2024-03-31'",
        "signup_date >= '2024-03-01'::date AND signup_date < '2024-03-01'::date + INTERVAL '1 month'",
    ],
)
def test_a_month_bounded_in_any_of_these_ways_covers_it(where):
    assert covers(f"SELECT COUNT(*) AS signups FROM users WHERE {where}", *MARCH)


@pytest.mark.parametrize(
    "where, period",
    [
        ("signup_date >= '2024-01-01'", YEAR),  # only the start: the old check passed this
        ("signup_date < '2025-01-01'", YEAR),
        ("signup_date >= '2023-01-01' AND signup_date < '2024-01-01'", YEAR),
        # The date columns are timestamps: these two stop at midnight on 31 December and miss that day.
        ("signup_date BETWEEN '2024-01-01' AND '2024-12-31'", YEAR),
        ("signup_date >= '2024-01-01' AND signup_date <= '2024-12-31'", YEAR),
        ("EXTRACT(YEAR FROM signup_date) = 2023", YEAR),
        ("EXTRACT(YEAR FROM signup_date) = 2024", MARCH),  # the whole year isn't March
        ("EXTRACT(YEAR FROM signup_date) = 2024 AND EXTRACT(MONTH FROM signup_date) = 3", YEAR),  # March isn't the year
        ("EXTRACT(YEAR FROM signup_date) = 2024 AND EXTRACT(QUARTER FROM signup_date) = 1", YEAR),  # nor is a quarter
        ("EXTRACT(YEAR FROM signup_date) = 2024 AND EXTRACT(MONTH FROM signup_date) IN (1, 2)", YEAR),
        ("EXTRACT(MONTH FROM signup_date) = 3", MARCH),  # of which year?
        ("DATE_TRUNC('month', signup_date) = '2024-02-01'", MARCH),
        ("country = 'EU'", YEAR),
        ("notes = 'from 2024-01-01 to 2025-01-01'", YEAR),  # the dates are in a text, bounding nothing
    ],
)
def test_other_bounds_or_missing_ones_do_not_cover_the_period(where, period):
    assert not covers(f"SELECT COUNT(*) AS signups FROM users WHERE {where}", *period)


def test_no_bound_is_needed_where_the_data_itself_starts_or_ends():
    assert covers("SELECT COUNT(*) AS users FROM users", "2022-01-01", "2026-09-25")
    assert covers("SELECT COUNT(*) FROM trials WHERE started_at >= '2026-09-01'", "2026-09-01", "2026-10-01")
    assert not covers("SELECT COUNT(*) FROM trials", "2026-09-01", "2026-10-01")
    assert covers("SELECT COUNT(*) FROM users WHERE signup_date >= '2026-04-01'", "2026-04-01", "")
    assert not covers("SELECT COUNT(*) FROM users WHERE signup_date < '2026-05-01'", "2026-04-01", "")


def test_bounds_are_read_across_filters_subqueries_and_several_queries():
    assert covers(by_id("churn_rate_2026_04").sql, "2026-04-01", "2026-05-01")
    assert not covers(by_id("churn_rate_2026_04").sql, "2026-05-01", "2026-06-01")
    two_years = (
        "SELECT COUNT(*) FILTER (WHERE d >= '2024-01-01' AND d < '2025-01-01') AS y2024, "
        "COUNT(*) FILTER (WHERE d >= '2025-01-01' AND d < '2026-01-01') AS y2025 FROM users"
    )
    assert covers(two_years, "2024-01-01", "2026-01-01")
    by_year = "SELECT COUNT(*) FILTER (WHERE EXTRACT(YEAR FROM d) = 2024) AS a, COUNT(*) FILTER (WHERE EXTRACT(YEAR FROM d) = 2025) AS b FROM users"
    assert covers(by_year, "2024-01-01", "2026-01-01")
    in_a_subquery = "SELECT COUNT(*) FROM users WHERE user_id IN (SELECT user_id FROM payments WHERE payment_date >= '2024-01-01' AND payment_date < '2025-01-01')"
    assert covers(in_a_subquery, *YEAR)
    assert covers("SELECT 1 FROM a WHERE d >= '2024-01-01';\n\nSELECT 2 FROM b WHERE d < '2025-01-01'", *YEAR)


def test_a_query_that_cannot_be_parsed_falls_back_to_finding_the_start_date_in_it():
    assert covers("SELEC ((( nonsense >= '2024-01-01'", *YEAR)
    assert not covers("SELEC ((( nonsense >= '2023-01-01'", *YEAR)


@pytest.mark.parametrize(
    "where, words",
    [
        ("d >= '2025-01-01' AND d < '2026-01-01'", "2025"),
        ("EXTRACT(YEAR FROM d) = 2025", "2025"),
        ("d >= '2024-01-01' AND d < '2026-01-01'", "2024 to 2025"),
        ("d >= '2026-04-01' AND d < '2026-05-01'", "April 2026"),
        ("DATE_TRUNC('month', d) = '2026-04-01'", "April 2026"),
        ("EXTRACT(YEAR FROM d) = 2026 AND EXTRACT(MONTH FROM d) = 12", "December 2026"),
        ("d >= '2025-01-01' AND d < '2025-07-01'", "January to June 2025"),
        ("d >= '2025-11-01' AND d < '2026-03-01'", "November 2025 to February 2026"),
        ("d >= '2025-03-03' AND d < '2025-06-15'", "3 March 2025 to 14 June 2025"),
        ("d::date BETWEEN '2025-03-03' AND '2025-06-14'", "3 March 2025 to 14 June 2025"),
        ("d >= '2025-03-03' AND d < '2025-03-04'", "3 March 2025"),
        ("DATE(d) = '2025-03-03'", "3 March 2025"),
    ],
)
def test_a_querys_bounds_are_said_in_words(where, words):
    assert described(f"SELECT SUM(amount_usd) AS revenue_usd FROM payments WHERE {where}") == words


@pytest.mark.parametrize(
    "sql",
    [
        None,
        "",
        "SELECT COUNT(*) FROM users",
        "SELECT 1 FROM users WHERE d >= '2025-01-01'",
        "SELEC ((( nonsense",
        "SELECT 1 FROM t WHERE d >= '2026-01-01' AND d < '2025-01-01'",
    ],
)
def test_a_query_without_a_start_and_an_end_gives_no_period(sql):
    assert described(sql) == ""


def test_the_span_of_several_bounds_is_the_period():
    assert described(by_id("churn_rate_month_start_2026_06").sql) == "June 2026"
    assert described(by_id("monthly_revenue_2025").sql) == "2025"
    assert described(by_id("trial_conversion_rate").sql) == ""


@pytest.mark.parametrize(
    "series",
    [
        "generate_series(DATE '2025-01-01', DATE '2025-12-01', INTERVAL '1 month')",
        "generate_series('2025-01-01'::date, '2025-12-01'::date, '1 month'::interval)",
        "generate_series('2025-01-01'::timestamp, '2025-12-01', interval '1 month')",
    ],
)
def test_a_series_of_months_laid_out_first_covers_its_months(series):
    sql = (
        f"SELECT m.month, COUNT(s.subscription_id) FROM {series} AS m(month) "
        "JOIN subscriptions s ON s.start_date < m.month + INTERVAL '1 month' "
        "AND (s.end_date IS NULL OR s.end_date >= m.month) GROUP BY m.month"
    )
    assert covers(sql, "2025-01-01", "2026-01-01")
    assert not covers(sql, "2024-01-01", "2025-01-01")
    assert described(sql) == "2025"
