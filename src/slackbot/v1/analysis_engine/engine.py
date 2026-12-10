"""PandasAI Agent: turn a question into SQL, run it on Postgres, and return the result.

Nothing connects on import. ``warm_up()`` (called by the Slack app at startup), or else
the first ``run()``, loads ``.env``, applies the shared Postgres patch, sets the LLM,
builds the five tables from the semantic layer, and opens the database connection.
Later calls reuse all of it.
"""

import logging
import os
import threading
from dataclasses import dataclass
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
- Cast to NUMERIC before dividing, e.g. CAST(x AS NUMERIC) / COUNT(*).
- Group by month with DATE_TRUNC('month', column); never TO_CHAR.
- Write no SQL comments.
- Bound a period with >= its first day and < the first day of the next period.
- Keep it short, since the answer waits on it: one SELECT where you can, with COUNT(*) FILTER (WHERE ...) for conditional counts instead of CTEs, and Python without comments."""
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
    """

    kind: Kind
    value: Any
    sql: str | None
    chart_path: str | None = None
    error: str | None = None
    code: str | None = None


EMPTY_HINT = "The answer came back empty (no rows or no value). Check the filters, joins, and date bounds."


class EmptyResultError(ValueError):
    """PandasAI's code ran but returned nothing; worth the one retry."""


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

    def _execute_sql_query(self, query: str) -> pd.DataFrame:
        self.sql_queries.append(query)
        return super()._execute_sql_query(query)

    def _run(self, code: str):
        self.sql_queries = []
        check_code(code)
        return self._response_parser.parse(self.execute_code(code), code)

    def ask(self, query: str, output_type: str | None = None):
        """Like ``Agent.chat``, with exactly one more attempt after an error or an empty answer.

        The failed code and its error go back to the LLM, as in PandasAI's own retries,
        which can otherwise make several more LLM calls. Code the check refuses counts as
        an error. A second empty answer is returned as it is, for the output checks.
        """
        self.start_new_conversation()
        self._state.output_type = output_type
        self._state.assign_prompt_id()
        try:
            response = self._run(self.generate_code(query))
            if not isinstance(response, ChartResponse) and is_empty(response.value):
                raise EmptyResultError(EMPTY_HINT)
            return response
        except Exception as exc:  # noqa: BLE001 - any error, or an empty answer, gets the one retry
            logger.info("PandasAI attempt failed with %s; retrying once", type(exc).__name__)
            code = self._regenerate_code_after_error(self._state.last_code_generated, exc)
        return self._run(code)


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


def to_result(response: Any, sql_queries: list[str]) -> EngineResult:
    """Convert a PandasAI response into an ``EngineResult``.

    Never calls ``str()`` on a ``ChartResponse``: that opens the image in a viewer.

    Parameters
    ----------
    response : pandasai.core.response.BaseResponse
    sql_queries : list of str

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
        return EngineResult(kind="chart", value=path, sql=sql, chart_path=path, code=code)
    if isinstance(response, DataFrameResponse):
        value = response.value
        if isinstance(value, pd.Series):
            value = value.to_frame()
        return EngineResult(kind="dataframe", value=value, sql=sql, code=code)
    if isinstance(response, NumberResponse):
        return EngineResult(kind="number", value=response.value, sql=sql, code=code)
    if isinstance(response, StringResponse):
        return EngineResult(kind="string", value=response.value, sql=sql, code=code)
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
        return to_result(response, agent.sql_queries)
