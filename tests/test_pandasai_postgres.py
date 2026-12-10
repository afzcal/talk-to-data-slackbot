"""Tests for the shared PandasAI patch that keeps Postgres SQL intact.

PandasAI 3.0.0 rewrites every query twice with sqlglot, reading it as generic SQL:
TO_CHAR loses its format and DECIMAL casts become DOUBLE PRECISION, which breaks
ROUND in Postgres. These run offline (no database, no LLM).
"""

import pytest
from pandasai.query_builders.sql_parser import SQLParser

from slackbot import pandasai_postgres

LOWEST_MONTH = (
    "SELECT TO_CHAR(payment_date, 'YYYY-MM') AS month, SUM(amount_usd) AS revenue "
    "FROM payments WHERE payment_date >= '2026-01-01' AND payment_date < '2026-09-01' "
    "GROUP BY TO_CHAR(payment_date, 'YYYY-MM') ORDER BY revenue ASC LIMIT 1"
)
CHURNED = "COUNT(*) FILTER (WHERE end_date >= DATE '2026-04-01' AND end_date < DATE '2026-05-01')"
WHERE_ACTIVE = (
    "FROM subscriptions WHERE plan IN ('monthly', 'annual') AND start_date < DATE '2026-05-01' "
    "AND (end_date IS NULL OR end_date >= DATE '2026-04-01')"
)
# The percentage shape models write. Unpatched, sqlglot wraps 100.0 * x in a DOUBLE PRECISION cast
# (even when x is already DECIMAL), and Postgres has no ROUND(double precision, integer).
CHURN_PERCENT = f"SELECT ROUND(100.0 * {CHURNED} / COUNT(*), 2) AS churn_rate_pct {WHERE_ACTIVE}"
CHURN_PERCENT_DECIMAL = f"SELECT ROUND(100.0 * CAST({CHURNED} AS DECIMAL) / COUNT(*), 2) AS churn_rate_pct {WHERE_ACTIVE}"
CHURN_PERCENT_CTE = (
    f"WITH churned AS (SELECT {CHURNED} AS n {WHERE_ACTIVE}), active AS (SELECT COUNT(*) AS n {WHERE_ACTIVE}) "
    "SELECT ROUND(100.0 * churned.n / active.n, 2) AS churn_rate_pct FROM churned, active"
)


def through_pandasai(sql: str, table: str) -> str:
    """The two rewrites a query gets on its way to Postgres, in PandasAI's order."""
    renamed = SQLParser.replace_table_and_column_names(sql, {table: table})
    return SQLParser.transpile_sql_dialect(renamed, to_dialect="postgres")


@pytest.fixture(autouse=True)
def patched():
    pandasai_postgres.apply()


def test_to_char_keeps_its_format():
    out = through_pandasai(LOWEST_MONTH, "payments")
    assert "TO_CHAR(" in out.upper()
    assert "'YYYY-MM'" in out


@pytest.mark.parametrize("sql", [CHURN_PERCENT, CHURN_PERCENT_DECIMAL, CHURN_PERCENT_CTE])
def test_percentage_division_is_not_cast_to_double_precision(sql):
    out = through_pandasai(sql, "subscriptions")
    assert "DOUBLE PRECISION" not in out.upper()
    assert "ROUND(" in out.upper()


def test_table_names_are_still_mapped():
    out = SQLParser.replace_table_and_column_names("SELECT COUNT(*) FROM payments", {"payments": "beam_payments"})
    assert "beam_payments" in out


def test_other_target_dialects_keep_pandasai_behavior():
    # PandasAI's own DuckDB path turns %s placeholders into ?; the patch must not change it.
    assert "?" in SQLParser.transpile_sql_dialect("SELECT * FROM t WHERE a = %s", to_dialect="duckdb")


def test_apply_twice_is_harmless():
    pandasai_postgres.apply()
    out = through_pandasai(LOWEST_MONTH, "payments")
    assert "'YYYY-MM'" in out


def test_refuses_an_unexpected_pandasai_version(monkeypatch):
    monkeypatch.setattr(pandasai_postgres, "_installed_version", lambda: "3.1.0")
    monkeypatch.setattr(pandasai_postgres, "_applied", False)
    with pytest.raises(RuntimeError, match="3.0.0"):
        pandasai_postgres.apply()
