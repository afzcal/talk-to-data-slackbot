"""Analysis engine: a question in, a number, text, table, or chart out, with its SQL.

PandasAI is imported only when a question is asked, so importing the bot
stays light and free of side effects.
"""

import logging
import os
from dataclasses import dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

Kind = Literal["number", "string", "dataframe", "chart", "error"]


@dataclass
class EngineResult:
    """What the engine hands to Response.

    Attributes
    ----------
    kind : {"number", "string", "dataframe", "chart", "error"}
        The shape of the answer.
    value : Any
        A number, a string, a pandas DataFrame, an absolute PNG path, or None.
    sql : str or None
        The SQL that produced it, queries joined by blank lines.
    error : str or None
        What went wrong, for the log only (never shown in Slack).
    """

    kind: Kind
    value: Any
    sql: str | None
    error: str | None = None


def to_result(response: Any, sql: list[str]) -> EngineResult:
    """Turn a PandasAI response into an ``EngineResult``.

    Parameters
    ----------
    response : pandasai.core.response.BaseResponse
        Number, string, dataframe, chart, or error response.
    sql : list of str
        The queries the response's code ran.

    Returns
    -------
    EngineResult
    """
    joined = ";\n\n".join(sql) or None
    kind = response.type
    if kind == "error":
        return EngineResult("error", None, joined, error=response.error)
    value = response.value
    if kind == "number" and hasattr(value, "item"):
        value = value.item()
    elif kind == "chart":
        value = os.path.abspath(value)
    return EngineResult(kind, value, joined)


def run_question(question: str) -> EngineResult:
    """Ask PandasAI one question over all five tables.

    Parameters
    ----------
    question : str
        The question as the router passes it on.

    Returns
    -------
    EngineResult
        Never raises: any failure comes back as kind "error".
    """
    from slackbot.v2.analysis_engine import pandasai_agent

    agent = None
    try:
        agent = pandasai_agent.make_agent()
        return to_result(agent.chat(question), agent.sql)
    except Exception as exc:  # noqa: BLE001 - the bot must always reply
        logger.warning("Engine failed: %s", type(exc).__name__)
        sql = ";\n\n".join(agent.sql) if agent is not None and agent.sql else None
        return EngineResult("error", None, sql, error=f"{type(exc).__name__}: {exc}")
