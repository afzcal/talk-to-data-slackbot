"""Analysis engine: a question in, a number, text, table, or chart out, with its SQL.

PandasAI is imported only on warm-up or the first question, so importing
the bot stays light and free of side effects.
"""

import logging
import os
from dataclasses import dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

Kind = Literal["number", "string", "dataframe", "chart", "error"]

SQL_RULES = """\
Write Postgres SQL for execute_sql_query that follows these rules:
- Group by month with DATE_TRUNC('month', column), never TO_CHAR.
- Bound a period with column >= its first day and column < the first day of the next period, never <= its \
last day: the date columns are timestamps.
- CAST(x AS NUMERIC) before dividing.
- Return raw values: no ROUND and no multiplying by 100 in SQL. Return a rate or share as a ratio between 0 and 1.
- No -- comments.
- Keep it to one compact query: prefer COUNT(*) FILTER (WHERE ...) to CTEs.
Keep the Python short (run the query, then set result) and reply with the code only."""

RESULT_RULES = {
    "number": 'Set result to {"type": "number", "value": ...} with the raw value as a Python int or float, '
    "unrounded (a rate or share as a ratio between 0 and 1).",
    "table": 'Set result to {"type": "dataframe", "value": ...}: one row per group, the group column first, '
    "then the raw values, unrounded.",
    "chart": "Don't draw anything. "
    'Set result to {"type": "dataframe", "value": ...} with the data to plot: the x values in the first column '
    "(for months, the first day of each month), then one column of raw values, unrounded.",
}


@dataclass(frozen=True)
class EngineRequest:
    """What the router hands the engine.

    Attributes
    ----------
    question : str
        The question, rewritten by the router when it needed it.
    metric, definition, period : str
        The terms the router settled, if any.
    filters : tuple of str
        Filters to apply.
    shape : str
        number, table, or chart.
    """

    question: str
    metric: str = ""
    definition: str = ""
    period: str = ""
    filters: tuple[str, ...] = ()
    shape: str = "number"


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


def build_prompt(request: EngineRequest) -> str:
    """Write the question PandasAI gets: the settled terms, the SQL rules, and the result format.

    The terms go in as their own lines, so a follow-up such as "And in May?"
    is complete even when the router didn't rewrite it. PandasAI puts this
    text in its first prompt and in its retry prompt, so the rules reach
    every PandasAI call.
    """
    lines = [request.question]
    for label, value in (
        ("Metric", request.metric),
        ("Definition", request.definition),
        ("Period", request.period),
        ("Filters", ", ".join(request.filters)),
    ):
        if value:
            lines.append(f"{label}: {value}")
    result_rule = RESULT_RULES.get(request.shape, RESULT_RULES["number"])
    return "\n".join(lines) + f"\n\n{SQL_RULES}\n{result_rule}"


def output_type(request: EngineRequest) -> str | None:
    """Ask PandasAI for a dataframe when the reply is a table or a chart."""
    return "dataframe" if request.shape in ("table", "chart") else None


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


def warm_up() -> None:
    """Load PandasAI, open the database pool, and fetch what doesn't change."""
    from slackbot.v2.analysis_engine import pandasai_agent

    pandasai_agent.warm_up()


def run_question(request: EngineRequest) -> EngineResult:
    """Ask PandasAI one question over all five tables.

    Parameters
    ----------
    request : EngineRequest
        The question and the terms the router settled.

    Returns
    -------
    EngineResult
        Never raises: any failure comes back as kind "error".
    """
    from slackbot.v2.analysis_engine import pandasai_agent

    agent = None
    try:
        agent = pandasai_agent.make_agent()
        return to_result(agent.chat(build_prompt(request), output_type=output_type(request)), agent.sql)
    except Exception as exc:  # noqa: BLE001 - the bot must always reply
        logger.warning("Engine failed: %s", type(exc).__name__)
        sql = ";\n\n".join(agent.sql) if agent is not None and agent.sql else None
        return EngineResult("error", None, sql, error=f"{type(exc).__name__}: {exc}")
