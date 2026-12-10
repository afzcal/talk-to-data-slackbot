"""Formatter: turn the engine's result into the reply posted in Slack.

The engine returns raw values and ratios; rounding, percentages, dollars,
and month names happen here. Under each answer a short line names the
metric, period, and filters the router settled (round 3 grows it into the
footer). Charts are drawn from the returned data by ``charts``.
"""

import logging
import numbers
import re

import pandas as pd

from slackbot.contract import BotReply
from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import Decision

logger = logging.getLogger(__name__)

ERROR_TEXT = "Sorry, I couldn't get an answer to that one. Try rephrasing it, or ask about a single table or month."
RATIO_NAME = re.compile(r"rate|share|pct|percent|ratio|conversion", re.IGNORECASE)


def format_value(value: float, unit: str) -> str:
    """Write one number for Slack.

    Parameters
    ----------
    value : float
        A raw value; rates and shares as ratios between 0 and 1.
    unit : str
        percent, usd, count, minutes, or other.

    Returns
    -------
    str
        e.g. "4.02%", "$91,632", "6,014", "12.3 minutes".
    """
    value = float(value)
    if unit == "percent":
        return f"{value * 100:.2f}%" if abs(value) <= 1 else f"{value:.2f}%"
    if unit == "usd":
        return f"${value:,.0f}" if value.is_integer() else f"${value:,.2f}"
    if unit == "count":
        return f"{int(value):,}" if value.is_integer() else f"{value:,.2f}"
    if unit == "minutes":
        return f"{value:,.1f} minutes"
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:.4f}" if abs(value) < 1 else f"{value:,.2f}"


def _with_terms(text: str, decision: Decision) -> str:
    parts = [p for p in (decision.metric, decision.period, *decision.filters) if p]
    return f"{text}\n_{' · '.join(parts)}_" if parts else text


def _date_text(stamp: pd.Timestamp) -> str:
    if stamp.day == 1 and stamp.hour == 0 and stamp.minute == 0:
        return stamp.strftime("%b %Y")
    return stamp.strftime("%Y-%m-%d")


def _table(frame: pd.DataFrame, unit: str) -> str:
    shown = frame.copy()
    numeric = [
        c
        for c in shown.columns
        if pd.api.types.is_numeric_dtype(shown[c]) and not pd.api.types.is_bool_dtype(shown[c])
    ]
    main = numeric[-1] if numeric else None
    for column in shown.columns:
        values = shown[column]
        if pd.api.types.is_datetime64_any_dtype(values):
            shown[column] = values.map(lambda v: _date_text(v) if pd.notna(v) else "")
        elif column in numeric:
            column_unit = unit if column == main else "other"
            if RATIO_NAME.search(str(column)) and values.dropna().between(0, 1).all():
                column_unit = "percent"
            shown[column] = values.map(lambda v, u=column_unit: format_value(v, u) if pd.notna(v) else "")
    return f"```\n{shown.to_string(index=False)}\n```"


def _chart(result: EngineResult, decision: Decision) -> BotReply | None:
    from slackbot.v2.response import charts

    title = decision.chart_title or decision.metric.replace("_", " ").capitalize() or "Chart"
    try:
        path = charts.draw_chart(result.value, title, decision.y_label, decision.unit)
    except Exception as exc:  # noqa: BLE001 - a chart that won't draw falls back to a table
        logger.warning("Chart failed: %s", type(exc).__name__)
        return None
    if path is None:
        return None
    return BotReply(text=_with_terms(f"*{title}*", decision), route="answer", sql=result.sql, chart_path=path)


def format_reply(result: EngineResult, decision: Decision) -> BotReply:
    """Write the Slack reply for one engine result.

    Parameters
    ----------
    result : EngineResult
        A number, string, DataFrame, chart, or error.
    decision : Decision
        The router's settled terms: unit, metric, period, filters, shape,
        and chart title.

    Returns
    -------
    BotReply
        Route "answer", or "error" when the engine failed. Error details
        stay out of the text; they belong in the log.
    """
    if result.kind == "error":
        return BotReply(text=ERROR_TEXT, route="error", sql=result.sql, chart_path=None)
    value = result.value
    if result.kind == "chart":
        title = decision.chart_title or "Chart"
        return BotReply(text=_with_terms(f"*{title}*", decision), route="answer", sql=result.sql, chart_path=value)
    if result.kind == "dataframe":
        if value.shape == (1, 1) and pd.api.types.is_numeric_dtype(value.iloc[:, 0]):
            value = value.iloc[0, 0]
        else:
            chart = _chart(result, decision) if decision.shape == "chart" else None
            if chart is not None:
                return chart
            text = _with_terms(_table(value, decision.unit), decision)
            return BotReply(text=text, route="answer", sql=result.sql, chart_path=None)
    if isinstance(value, numbers.Real) and not isinstance(value, bool):
        text = f"*{format_value(value, decision.unit)}*"
    else:
        text = str(value)
    return BotReply(text=_with_terms(text, decision), route="answer", sql=result.sql, chart_path=None)
