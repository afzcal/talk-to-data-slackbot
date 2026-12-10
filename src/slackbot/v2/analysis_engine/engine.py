"""Analysis engine: a question in, a number, text, table, or chart out, with its SQL.

The bot calls ``run_question`` and ``warm_up``, which hand the work to the
engine's own process (``process`` and ``server``). That process calls
``run_here`` and ``warm_up_here``, the only code that loads PandasAI, so
importing the bot stays light and the generated code never runs next to
the Slack tokens.
"""

import io
import logging
import os
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Literal

import pandas as pd

from slackbot.v2.analysis_engine import verified
from slackbot.v2.analysis_engine.out_of_scope import load_out_of_scope

logger = logging.getLogger(__name__)

Kind = Literal["number", "string", "dataframe", "chart", "error"]
VERIFIED = "verified query"
AI_WRITTEN = "AI-written SQL"
MAX_ERROR_CHARS = 500

SQL_RULES = """\
Write Postgres SQL for execute_sql_query that follows these rules:
- Group by month with DATE_TRUNC('month', column), never TO_CHAR.
- Bound a period with column >= its first day and column < the first day of the next period, never <= its \
last day: the date columns are timestamps.
- CAST(x AS NUMERIC) before dividing.
- Return raw values: no ROUND and no multiplying by 100 in SQL. Return a rate or share as a ratio between 0 and 1.
- No -- comments.
- Keep it to one compact query: prefer COUNT(*) FILTER (WHERE ...) to CTEs.
- For a measure of each month of a period, lay out the months first, one row per month: FROM \
generate_series(DATE 'first month', DATE 'last month', INTERVAL '1 month') AS m(month), ending no later than \
September 2026 (the data ends on 2026-09-24). Then join the rows to each month by the measure's own definition. \
Something that lasts over time, such as a subscription, counts in every month it was active (started before the \
next month's 1st, and no end or an end on or after the month's 1st), and an end or other event counts in the month \
its date falls in. Never filter such rows to the period on their start or end dates, and never group them by one of \
their own dates.
Keep the Python short (run the query, then set result) and reply with the code only."""

RESULT_RULES = {
    "number": 'Set result to {"type": "dataframe", "value": ...} with the query\'s rows as they are: raw values, '
    "unrounded, in clearly named columns (e.g. revenue_usd, signups, churn_rate). For a rate or share, also return "
    "the two counts behind it. When the question asks which, who, or what comes first, return one row per "
    "candidate, its name first and its value next, largest first.",
    "table": 'Set result to {"type": "dataframe", "value": ...}: one row per group, the group column first, '
    "then the raw values, unrounded, in clearly named columns.",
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
    verified_id : str
        The verified question this one matches exactly, if any: its SQL
        runs directly, without PandasAI.
    feedback : str
        Why the previous attempt at this question failed, for a retry.
    period_start, period_end : str
        The period's bounds as ISO dates, the end exclusive, if known.
    """

    question: str
    metric: str = ""
    definition: str = ""
    period: str = ""
    filters: tuple[str, ...] = ()
    shape: str = "number"
    verified_id: str = ""
    feedback: str = ""
    period_start: str = ""
    period_end: str = ""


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
        What went wrong, for the log and the retry only (never shown in Slack).
    source : str
        "verified query" or "AI-written SQL".
    retries : tuple of str
        Why PandasAI regenerated its code, if it did.
    tokens : int
        Tokens PandasAI's LLM calls used.
    prompt : str
        What PandasAI sent to the LLM, for the log.
    """

    kind: Kind
    value: Any
    sql: str | None
    error: str | None = None
    source: str = AI_WRITTEN
    retries: tuple[str, ...] = ()
    tokens: int = 0
    prompt: str = ""


def _period_line(request: EngineRequest) -> str:
    if request.period_start and request.period_end:
        bounds = f"from {request.period_start} up to but not including {request.period_end}"
        return f"{request.period} ({bounds})" if request.period else bounds
    return request.period


def build_prompt(request: EngineRequest) -> str:
    """Write the question PandasAI gets: the settled terms, checked examples, the SQL rules, and the result format.

    The terms go in as their own lines, so a follow-up such as "And in May?"
    is complete even when the router didn't rewrite it. Up to two verified
    questions about the same metric go in as examples, then what Beam's
    data doesn't cover, and on a retry why the last attempt failed.
    """
    lines = [request.question]
    for label, value in (
        ("Metric", request.metric),
        ("Definition", request.definition),
        ("Period", _period_line(request)),
        ("Filters (they pick who counts; a date in them doesn't change the period)", ", ".join(request.filters)),
    ):
        if value:
            lines.append(f"{label}: {value}")
    examples = verified.examples_for(request.metric) if request.metric else []
    if examples:
        lines.append("\nChecked examples (their SQL is known to be right; adapt it):")
        lines.extend(f"Q: {example.question}\nSQL: {example.sql}" for example in examples)
    topics = "; ".join(f"{topic.topic} ({topic.reason.rstrip('.')})" for topic in load_out_of_scope())
    lines.append(
        f"\nBeam's data doesn't cover: {topics}. If the question needs any of these, "
        'set result to {"type": "string", "value": ...} saying the data isn\'t there.'
    )
    if request.feedback:
        lines.append(f"\nA previous attempt failed: {request.feedback}\nWrite it differently this time.")
    result_rule = RESULT_RULES.get(request.shape, RESULT_RULES["number"])
    return "\n".join(lines) + f"\n\n{SQL_RULES}\n{result_rule}"


def output_type(request: EngineRequest) -> str:
    """Ask PandasAI for a dataframe whatever the shape: named columns say what each value is."""
    return "dataframe"


def _plain_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Return the frame with Postgres NUMERIC values (Python Decimals) as floats and a plain index."""
    frame = frame.reset_index(drop=True)
    for column in frame.columns:
        values = frame[column].dropna()
        if frame[column].dtype == object and len(values) and all(isinstance(v, Decimal) for v in values):
            frame[column] = frame[column].astype(float)
    return frame


def short_error(text: str) -> str:
    """Cut a traceback down to its cause: the first exception line and what follows it, without file paths."""
    lines = [line for line in str(text).splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if re.match(r"^[A-Za-z_][\w.]*:\s", line):
            rest = [extra for extra in lines[index + 1 : index + 3] if not extra.startswith(("Traceback", "The above"))]
            return " ".join([line, *rest])[:MAX_ERROR_CHARS]
    return " ".join(lines[-2:])[:MAX_ERROR_CHARS]


def _scrub(text: str) -> str:
    """Take the database login and API keys out of an error message before it leaves the engine."""
    for name, value in os.environ.items():
        if value and len(value) >= 4 and (name.startswith("DB_") or name.endswith(("_KEY", "_TOKEN", "_SECRET"))):
            text = text.replace(value, "***")
    return text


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
    joined = ";\n\n".join(query.strip() for query in sql) or None
    kind = response.type
    if kind == "error":
        return EngineResult("error", None, joined, error=_scrub(short_error(response.error)))
    value = response.value
    if kind == "number":
        value = value.item() if hasattr(value, "item") else float(value) if isinstance(value, Decimal) else value
    elif kind == "dataframe":
        value = _plain_frame(value)
    elif kind == "chart":
        value = os.path.abspath(value)
    return EngineResult(kind, value, joined)


def to_dict(result: EngineResult) -> dict:
    """Make a result JSON-ready, to cross between the engine process and the bot."""
    data = asdict(result) | {"retries": list(result.retries)}
    if result.kind == "dataframe":
        data["value"] = result.value.to_json(orient="table", index=False)
    return data


def from_dict(data: dict) -> EngineResult:
    """Rebuild a result from ``to_dict``'s output; tables keep their dates and numbers."""
    data = dict(data) | {"retries": tuple(data.get("retries") or ())}
    if data["kind"] == "dataframe":
        data["value"] = pd.read_json(io.StringIO(data["value"]), orient="table")
    return EngineResult(**data)


def request_to_dict(request: EngineRequest) -> dict:
    """Make a request JSON-ready."""
    return asdict(request) | {"filters": list(request.filters)}


def request_from_dict(data: dict) -> EngineRequest:
    """Rebuild a request from ``request_to_dict``'s output."""
    return EngineRequest(**(dict(data) | {"filters": tuple(data.get("filters") or ())}))


def run_here(request: EngineRequest) -> EngineResult:
    """Answer one question in this process: a verified question by its own SQL, anything else through PandasAI.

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

    item = verified.by_id(request.verified_id) if request.verified_id else None
    if item is not None:
        try:
            return EngineResult("dataframe", _plain_frame(pandasai_agent.run_sql(item.sql)), item.sql, source=VERIFIED)
        except Exception as exc:  # noqa: BLE001 - the bot must always reply
            logger.warning("Verified query %s failed: %s", item.id, type(exc).__name__)
            error = _scrub(short_error(f"{type(exc).__name__}: {exc}"))
            return EngineResult("error", None, item.sql, error=error, source=VERIFIED)

    agent = None
    try:
        agent = pandasai_agent.make_agent()
        result = to_result(agent.chat(build_prompt(request), output_type=output_type(request)), agent.sql)
    except Exception as exc:  # noqa: BLE001 - the bot must always reply
        logger.warning("Engine failed: %s", type(exc).__name__)
        sql = ";\n\n".join(agent.sql) if agent is not None and agent.sql else None
        result = EngineResult("error", None, sql, error=_scrub(short_error(f"{type(exc).__name__}: {exc}")))
    result.tokens, result.prompt = pandasai_agent.take_usage()
    result.retries = tuple(agent.retry_reasons) if agent is not None else ()
    return result


def warm_up_here() -> None:
    """Load PandasAI in this process, open the database pool, and fetch what doesn't change."""
    from slackbot.v2.analysis_engine import pandasai_agent

    pandasai_agent.warm_up()


def warm_up() -> None:
    """Start the engine process and warm it up. A failure is only logged; the first question then pays for it."""
    from slackbot.v2.analysis_engine import process

    try:
        reply = process.ENGINE.call({"op": "warm_up"}, process.WARM_UP_TIMEOUT)
        if not reply.get("ok"):
            logger.warning("Engine warm-up failed: %s", reply.get("error"))
        elif reply.get("slack_variables"):
            logger.warning("The engine process still held %s Slack variable(s) after warm-up", reply["slack_variables"])
    except Exception as exc:  # noqa: BLE001 - startup goes on
        logger.warning("Engine warm-up failed: %s", type(exc).__name__)


def run_question(request: EngineRequest) -> EngineResult:
    """Answer one question in the engine process.

    Parameters
    ----------
    request : EngineRequest
        The question and the terms the router settled.

    Returns
    -------
    EngineResult
        Never raises: any failure, including an engine process that died
        or didn't answer in time, comes back as kind "error".
    """
    from slackbot.v2.analysis_engine import process

    try:
        reply = process.ENGINE.call({"op": "run", "request": request_to_dict(request)}, process.RUN_TIMEOUT)
        if not reply.get("ok"):
            return EngineResult("error", None, None, error=str(reply.get("error") or "the engine gave no reason"))
        return from_dict(reply["result"])
    except Exception as exc:  # noqa: BLE001 - the bot must always reply
        logger.warning("Engine process failed: %s", type(exc).__name__)
        return EngineResult("error", None, None, error=f"{type(exc).__name__}: {exc}")
