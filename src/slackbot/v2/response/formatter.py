"""Formatter: turn the engine's result into the reply posted in Slack.

Round 1 is a plain reply. Round 3 adds the footer, link stripping, and
``sql`` replies here, and output checks before this step.
"""

from slackbot.contract import BotReply
from slackbot.v2.analysis_engine.engine import EngineResult

ERROR_TEXT = "Sorry, I couldn't get an answer to that one. Try rephrasing it, or ask about a single table or month."


def _number(value: float) -> str:
    if float(value).is_integer():
        return f"{int(value):,}"
    if abs(value) < 1:
        return f"{value:.4f}"
    return f"{value:,.2f}"


def format_reply(result: EngineResult) -> BotReply:
    """Write the Slack reply for one engine result.

    Parameters
    ----------
    result : EngineResult
        A number, string, DataFrame, chart, or error.

    Returns
    -------
    BotReply
        Route "answer", or "error" when the engine failed. Error details
        stay out of the text; they belong in the log.
    """
    if result.kind == "error":
        return BotReply(text=ERROR_TEXT, route="error", sql=result.sql, chart_path=None)
    chart_path = None
    if result.kind == "number":
        text = _number(result.value)
    elif result.kind == "dataframe":
        table = result.value.to_string(index=False, float_format=_number)
        text = f"```\n{table}\n```"
    elif result.kind == "chart":
        text = "Here's the chart."
        chart_path = result.value
    else:
        text = str(result.value)
    return BotReply(text=text, route="answer", sql=result.sql, chart_path=chart_path)
