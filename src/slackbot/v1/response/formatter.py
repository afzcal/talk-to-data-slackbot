"""Formatter: turn the engine's result into the reply posted in Slack.

The SQL returns raw values and ratios; rounding and percentages happen here, by the
unit the router gave (count, usd, percent, minutes). Charts are drawn from the rows,
with the rows as a table under them. When the router chose the period, the reply says
so. Round 3 adds each answer's definition and period, and the output checks.
"""

import numbers
import re

import pandas as pd

from slackbot.contract import BotReply
from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.orchestration.router import Decision
from slackbot.v1.response.charts import ChartError, draw_chart

ERROR_TEXT = "Sorry, I couldn't answer that. Try rewording the question."
CHART_TEXT = "Here's the chart."
MAX_ROWS = 20
RATIO_NAME = re.compile(r"rate|share|ratio|pct|percent|conversion|churn", re.IGNORECASE)
TIMES_100 = re.compile(r"\*\s*100(\.0*)?\b|\b100(\.0*)?\s*\*")


def format_number(value: numbers.Number) -> str:
    """Whole numbers with thousands separators; others with 2 decimals, or 4 below 1."""
    value = float(value)
    if value.is_integer():
        return f"{int(value):,}"
    if abs(value) < 1:
        return f"{value:.4f}"
    return f"{value:,.2f}"


def format_value(value: numbers.Number, unit: str, already_percent: bool = False) -> str:
    """Round and label one number by its unit.

    Parameters
    ----------
    value : number
    unit : {"count", "usd", "percent", "minutes", "none"}
    already_percent : bool
        The value was multiplied by 100 before it got here.

    Returns
    -------
    str
    """
    value = float(value)
    if unit == "percent":
        return f"{value if already_percent or abs(value) > 1 else value * 100:.2f}%"
    if unit == "usd":
        amount = f"{abs(value):,.0f}" if value.is_integer() else f"{abs(value):,.2f}"
        return f"-${amount}" if value < 0 else f"${amount}"
    if unit == "minutes":
        return f"{value:,.1f} minutes"
    if unit == "count":
        return f"{round(value):,}"
    return format_number(value)


def _format_column(values: pd.Series, name: str, unit: str) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(values):
        if (values.dt.day == 1).all() and (values.dt.hour == 0).all():
            return values.dt.strftime("%b %Y")
        return values.dt.strftime("%Y-%m-%d")
    if pd.api.types.is_bool_dtype(values) or not pd.api.types.is_numeric_dtype(values):
        return values
    if unit == "percent" and RATIO_NAME.search(str(name)) and values.abs().max() <= 1:
        return values.map(lambda v: f"{v * 100:.2f}%")
    if pd.api.types.is_float_dtype(values) and not (values.dropna() % 1 == 0).all():
        return values.map(lambda v: f"{v:,.2f}")
    return values.map(lambda v: f"{v:,.0f}" if pd.notna(v) else "")


def format_table(df: pd.DataFrame, unit: str = "none") -> str:
    """A Slack code block with at most ``MAX_ROWS`` rows, numbers rounded by unit."""
    shown = df.head(MAX_ROWS).copy()
    for column in shown.columns:
        shown[column] = _format_column(shown[column], column, unit)
    text = f"```\n{shown.to_string(index=False)}\n```"
    if len(df) > MAX_ROWS:
        text += f"\n(first {MAX_ROWS} of {len(df)} rows)"
    return text


def _period_note(decision: Decision | None) -> str:
    if decision is None or not decision.assumed_period:
        return ""
    latest = ", the latest complete month" if decision.assumed_period == "August 2026" else ""
    return f"\n_No period given, so I used {decision.assumed_period}{latest}._"


def format_reply(result: EngineResult, decision: Decision | None = None) -> BotReply:
    """Build the ``BotReply`` for one engine result.

    Parameters
    ----------
    result : EngineResult
    decision : Decision | None
        The router's decision: unit, output, chart title, and any assumed period.

    Returns
    -------
    BotReply
    """
    if result.kind == "error":
        return BotReply(text=ERROR_TEXT, route="error", sql=result.sql, chart_path=None)
    unit = decision.unit if decision else "none"
    chart_path = result.chart_path
    if result.kind == "number":
        scaled = bool(TIMES_100.search(f"{result.sql or ''}\n{result.code or ''}"))
        text = format_value(result.value, unit, already_percent=scaled)
    elif result.kind == "dataframe" and decision is not None and decision.output == "chart":
        title = decision.title or decision.question
        try:
            chart_path = draw_chart(result.value, title, unit)
            text = f"*{title}*\n{format_table(result.value, unit)}"
        except ChartError:
            text = format_table(result.value, unit)
    elif result.kind == "dataframe":
        text = format_table(result.value, unit)
    elif result.kind == "chart":
        text = CHART_TEXT
    else:
        text = str(result.value)
    return BotReply(text=text + _period_note(decision), route="answer", sql=result.sql, chart_path=chart_path)
