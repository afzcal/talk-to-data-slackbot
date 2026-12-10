"""Formatter: turn the engine's result into the reply posted in Slack.

Round 1 is a plain reply: the value itself. Round 3 adds the definition and period,
and the output checks in front of it.
"""

import numbers

import pandas as pd

from slackbot.contract import BotReply
from slackbot.v1.analysis_engine.engine import EngineResult

ERROR_TEXT = "Sorry, I couldn't answer that. Try rewording the question."
CHART_TEXT = "Here's the chart."
MAX_ROWS = 20


def format_number(value: numbers.Number) -> str:
    """Whole numbers with thousands separators; others with 2 decimals, or 4 below 1."""
    value = float(value)
    if value.is_integer():
        return f"{int(value):,}"
    if abs(value) < 1:
        return f"{value:.4f}"
    return f"{value:,.2f}"


def format_table(df: pd.DataFrame) -> str:
    """A Slack code block with at most ``MAX_ROWS`` rows."""
    text = f"```\n{df.head(MAX_ROWS).to_string(index=False)}\n```"
    if len(df) > MAX_ROWS:
        text += f"\n(first {MAX_ROWS} of {len(df)} rows)"
    return text


def format_reply(result: EngineResult) -> BotReply:
    """Build the ``BotReply`` for one engine result.

    Parameters
    ----------
    result : EngineResult

    Returns
    -------
    BotReply
    """
    if result.kind == "error":
        return BotReply(text=ERROR_TEXT, route="error", sql=result.sql, chart_path=None)
    if result.kind == "number":
        text = format_number(result.value)
    elif result.kind == "dataframe":
        text = format_table(result.value)
    elif result.kind == "chart":
        text = CHART_TEXT
    else:
        text = str(result.value)
    return BotReply(text=text, route="answer", sql=result.sql, chart_path=result.chart_path)
