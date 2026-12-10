"""PandasAI Agent: turn a question into SQL, run it on Postgres, and return the result.

Nothing connects on import. ``warm_up()`` (called by the Slack app at startup), or else
the first ``run()``, loads ``.env``, applies the shared Postgres patch, sets the LLM,
builds the five tables from the semantic layer, and opens the database connection.
Later calls reuse all of it.
"""

import logging
import os
import re
import threading
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Literal

import matplotlib
import pandas as pd
import pandasai as pai
from dotenv import load_dotenv
from pandasai import Agent
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
    NumberResponse,
    StringResponse,
)

from slackbot import pandasai_postgres
from slackbot.v1 import llm
from slackbot.v1.analysis_engine.code_check import check_code
from slackbot.v1.analysis_engine.database import Database
from slackbot.v1.analysis_engine.semantic_layer import (
    REPO_ROOT,
    TABLES,
    connection_from_env,
    load_table,
)

logger = logging.getLogger(__name__)

PANDASAI_LOGGER = "pandasai.helpers.logger"
PANDASAI_LOG_PATH = REPO_ROOT / "pandasai.log"

# AGENTS.md's SQL rules, plus raw values: Response does the rounding and percentages.
SQL_NOTES = """Notes for the Postgres SQL:
- Return raw values: counts, sums, averages, and ratios. No ROUND and no multiplying by 100, in SQL or in Python; the bot rounds and formats the numbers.
- Return a share or rate as a ratio between 0 and 1, and a single value as type number.
- For a share or rate, have the SQL also return its top and bottom counts, as columns named numerator and denominator next to the ratio; the answer is still the ratio, as type number.
- Cast to NUMERIC before dividing, e.g. CAST(x AS NUMERIC) / COUNT(*).
- Group by month with DATE_TRUNC('month', column); never TO_CHAR.
- Write no SQL comments.
- Bound a period with >= its first day and < the first day of the next period.
- Keep it short, since the answer waits on it: one SELECT where you can, with COUNT(*) FILTER (WHERE ...) for conditional counts instead of CTEs, and Python without comments.
- A rate for each month of a period over the rows active at any point in each month, such as churn (subscriptions that ended among those active in the month): lay out the months first, one row per month, from generate_series in the SELECT list of a subquery (PandasAI refuses a function directly in FROM as an unknown table). Then LEFT JOIN the rows active at any point in each month (started before the next month's 1st, and end empty or on or after the month's 1st). Per month, the bottom counts those active rows and the top counts the ones among them whose end date falls in the month; return both counts and the rate. For these rates, never filter the table on its own start or end date for the whole period first, and never group the rows by their end date: that leaves only the rows that ended, so the top equals the bottom. Rates whose rows each belong to one month by a date of their own, such as trial conversion by start month or the share of signups on iOS by month, keep grouping by that date with DATE_TRUNC. For churn of the base at the start of the month, count only rows that started before the month's 1st, in both the top and the bottom. With first_month and last_month as DATE literals, e.g. SELECT m.month_start, COUNT(s.subscription_id) FILTER (WHERE s.end_date >= m.month_start AND s.end_date < m.month_start + INTERVAL '1 month') AS ended, COUNT(s.subscription_id) AS active FROM (SELECT generate_series(first_month, last_month, INTERVAL '1 month') AS month_start) AS m LEFT JOIN subscriptions s ON s.plan IN ('monthly', 'annual') AND s.start_date < m.month_start + INTERVAL '1 month' AND (s.end_date IS NULL OR s.end_date >= m.month_start) GROUP BY m.month_start ORDER BY m.month_start; then the rate is ended divided by active."""
ROWS_NOTE = "Return the rows as a DataFrame; don't draw a chart."

Kind = Literal["number", "string", "dataframe", "chart", "error"]


@dataclass
class EngineResult:
    """What the engine hands to Response.

    Attributes
    ----------
    kind : {"number", "string", "dataframe", "chart", "error"}
    value : Any
        The number, string, or DataFrame; the chart path for charts; None for errors.
    sql : str | None
        The SQL that ran, several queries separated by blank lines.
    chart_path : str | None
        Absolute path to the chart PNG.
    error : str | None
        A short error label (never a connection string or traceback).
    code : str | None
        The Python code PandasAI ran.
    rows : pandas.DataFrame | None
        What the last SQL query returned, such as a rate's top and bottom counts.
    """

    kind: Kind
    value: Any
    sql: str | None
    chart_path: str | None = None
    error: str | None = None
    code: str | None = None
    rows: Any = None


EMPTY_HINT = "The answer came back empty (no rows or no value). Check the filters, joins, and date bounds."
SAME_ROWS_HINT = (
    "The rate came out as 100% in every row: its top and bottom counted the same rows. That happens when the table "
    "is filtered on the event's date (such as end_date) for the period, or grouped by one of its own dates, before "
    "counting, so only the rows with the event are left. Lay out the periods first, with generate_series in the "
    "SELECT list of a subquery (not directly in FROM), then for each one count over all the rows: the bottom is "
    "every row active at any point in it, and the top is the ones whose event date falls in it."
)
RATE_WORDS = {"rate", "share", "ratio", "pct", "percent", "percentage", "proportion"}


class EmptyResultError(ValueError):
    """PandasAI's code ran but returned nothing; worth the one retry."""


class SameTopAndBottomError(ValueError):
    """A rate's top and bottom counted the same rows in every row; worth the one retry."""


def _is_rate_name(name) -> bool:
    return bool(RATE_WORDS & set(re.split(r"[^a-z]+", str(name).lower())))


def same_top_and_bottom(value: Any) -> bool:
    """True for rows of a rate whose top and bottom counts are the same in every row.

    Needs a column named as a rate (rate, share, ratio, percent) at 1 or 100 in every row,
    and two whole-number count columns beside it that are equal in every row. Plain counts,
    durations, and a single row never count.
    """
    if not isinstance(value, pd.DataFrame) or len(value) < 2:
        return False
    numeric = [
        c for c in value.columns
        if pd.api.types.is_numeric_dtype(value[c]) and not pd.api.types.is_bool_dtype(value[c]) and not value[c].isna().any()
    ]
    if not any(_is_rate_name(c) and (value[c].eq(1).all() or value[c].eq(100).all()) for c in numeric):
        return False
    counts = [c for c in numeric if not _is_rate_name(c) and (value[c] % 1 == 0).all() and (value[c] > 0).all()]
    return any(value[a].eq(value[b]).all() for a, b in combinations(counts, 2))


def is_empty(value: Any) -> bool:
    """True for no value: None, NaN, a blank string, or a DataFrame or Series with no rows."""
    if value is None:
        return True
    if isinstance(value, (pd.DataFrame, pd.Series)):
        return value.empty
    if isinstance(value, str):
        return not value.strip()
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


class _RecordingAgent(Agent):
    """A PandasAI Agent that checks its code, keeps the SQL it runs, and retries at most once."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sql_queries: list[str] = []
        self.sql_rows: pd.DataFrame | None = None

    def _execute_sql_query(self, query: str) -> pd.DataFrame:
        self.sql_queries.append(query)
        self.sql_rows = super()._execute_sql_query(query)
        return self.sql_rows

    def _run(self, code: str):
        """Check and run the code; a single value that is None or NaN comes back as an empty answer.

        PandasAI's parser rejects such a value (``InvalidOutputValueMismatch``), which would
        turn a query that found nothing into an error.
        """
        self.sql_queries, self.sql_rows = [], None
        check_code(code)
        result = self.execute_code(code)
        if isinstance(result, dict) and result.get("type") != "plot":
            value = result.get("value")
            if not isinstance(value, (pd.DataFrame, pd.Series)) and is_empty(value):
                return StringResponse("", code)
        return self._response_parser.parse(result, code)

    def ask(self, query: str, output_type: str | None = None):
        """Like ``Agent.chat``, with exactly one more attempt after an error, an empty answer, or a rate whose
        top equals its bottom in every row.

        The failed code and its error go back to the LLM, as in PandasAI's own retries,
        which can otherwise make several more LLM calls. Code the check refuses counts as
        an error. A second empty answer is returned as it is, for the output checks.
        """
        self.start_new_conversation()
        self._state.output_type = output_type
        self._state.assign_prompt_id()
        first = None
        try:
            response = self._run(self.generate_code(query))
            if not isinstance(response, ChartResponse) and is_empty(response.value):
                raise EmptyResultError(EMPTY_HINT)
            if same_top_and_bottom(response.value):
                first = response
                raise SameTopAndBottomError(SAME_ROWS_HINT)
            return response
        except Exception as exc:  # noqa: BLE001 - any error, or an empty answer, gets the one retry
            logger.info("PandasAI attempt failed with %s; retrying once", type(exc).__name__)
            code = self._regenerate_code_after_error(self._state.last_code_generated, exc)
            if first is None:
                return self._run(code)
        rows, queries = self.sql_rows, self.sql_queries
        try:
            retry = self._run(code)
            if not is_empty(retry.value):
                return retry
        except Exception as retry_exc:  # noqa: BLE001 - a failed retry keeps the first answer, which may be right
            logger.info("The retry after a 100%% rate failed with %s; keeping the first answer", type(retry_exc).__name__)
        self.sql_rows, self.sql_queries = rows, queries
        return first


_lock = threading.Lock()
_configured = False
_frames: dict = {}
_db: Database | None = None


def _make_llm():
    from pandasai_litellm.litellm import LiteLLM

    return LiteLLM(model=llm.model(), temperature=0)


def _route_pandasai_log() -> None:
    """Send PandasAI's log (full prompts and code) to pandasai.log only, not the console."""
    log = logging.getLogger(PANDASAI_LOGGER)
    log.propagate = False
    log.setLevel(logging.INFO)
    if not log.handlers:
        handler = logging.FileHandler(PANDASAI_LOG_PATH)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(handler)


def _configure() -> None:
    global _configured
    if _configured:
        return
    load_dotenv()
    pandasai_postgres.apply()
    matplotlib.use("Agg")
    _route_pandasai_log()
    # One set() call: set() replaces the whole config, so a later one would reset max_retries.
    pai.config.set({"llm": _make_llm(), "max_retries": 1, "save_logs": False})
    _configured = True


def _frames_for(tables: list[str]) -> list:
    global _db
    if not _frames:
        connection = connection_from_env()
        _db = Database(connection)
        for table in TABLES:
            _frames[table] = load_table(table, connection, read_sql=_db.load)
    return [_frames[table] for table in tables]


def warm_up() -> None:
    """Do the slow one-time work now: config, patch, datasets, connection, samples, and counts."""
    with _lock:
        _configure()
        frames = _frames_for(list(TABLES))
        _db.connect()
        for df in frames:
            df.head()
            df.rows_count  # noqa: B018 - loads and caches the count


def build_prompt(question: str, context: str | None = None, output_type: str | None = None) -> str:
    """Put the SQL notes and any thread context in front of the question.

    Parameters
    ----------
    question : str
    context : str | None
    output_type : str | None
        ``"dataframe"`` adds a request for rows, not a chart.

    Returns
    -------
    str
    """
    parts = [SQL_NOTES]
    if context:
        parts.append(context)
    if output_type == "dataframe":
        parts.append(ROWS_NOTE)
    parts.append(f"Question: {question}")
    return "\n\n".join(parts)


def to_result(response: Any, sql_queries: list[str], rows: pd.DataFrame | None = None) -> EngineResult:
    """Convert a PandasAI response into an ``EngineResult``.

    Never calls ``str()`` on a ``ChartResponse``: that opens the image in a viewer.

    Parameters
    ----------
    response : pandasai.core.response.BaseResponse
    sql_queries : list of str
    rows : pandas.DataFrame | None
        What the last query returned.

    Returns
    -------
    EngineResult
    """
    sql = "\n\n".join(sql_queries) or None
    code = getattr(response, "last_code_executed", None)
    if isinstance(response, ErrorResponse):
        return EngineResult(kind="error", value=None, sql=sql, error="ErrorResponse", code=code)
    if isinstance(response, ChartResponse):
        path = os.path.abspath(response.value)
        return EngineResult(kind="chart", value=path, sql=sql, chart_path=path, code=code, rows=rows)
    if isinstance(response, DataFrameResponse):
        value = response.value
        if isinstance(value, pd.Series):
            value = value.to_frame()
        return EngineResult(kind="dataframe", value=value, sql=sql, code=code, rows=rows)
    if isinstance(response, NumberResponse):
        return EngineResult(kind="number", value=response.value, sql=sql, code=code, rows=rows)
    if isinstance(response, StringResponse):
        return EngineResult(kind="string", value=response.value, sql=sql, code=code, rows=rows)
    return EngineResult(kind="error", value=None, sql=sql, error=type(response).__name__, code=code)


def run(
    question: str, tables: list[str], context: str | None = None, output_type: str | None = None
) -> EngineResult:
    """Answer one question with PandasAI over the given tables.

    Calls run one at a time: PandasAI's config and matplotlib are global.

    Parameters
    ----------
    question : str
    tables : list of str
        Names from ``TABLES``.
    context : str | None
        What the thread has already settled.
    output_type : str | None
        ``"dataframe"`` to ask for rows (tables and charts); None lets PandasAI choose.

    Returns
    -------
    EngineResult
    """
    with _lock:
        _configure()
        agent = _RecordingAgent(_frames_for(tables))
        try:
            response = agent.ask(build_prompt(question, context, output_type), output_type)
        except Exception as exc:  # noqa: BLE001 - any PandasAI, LLM, or DB failure becomes an error reply
            logger.warning("PandasAI failed with %s", type(exc).__name__)
            sql = "\n\n".join(agent.sql_queries) or None
            return EngineResult(kind="error", value=None, sql=sql, error=type(exc).__name__)
        return to_result(response, agent.sql_queries, agent.sql_rows)
