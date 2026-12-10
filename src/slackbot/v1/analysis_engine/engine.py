"""PandasAI Agent: turn a question into SQL, run it on Postgres, and return the result.

Nothing connects on import. The first ``run()`` loads ``.env``, sets the LLM, and builds
the five tables from the semantic layer; later calls reuse them.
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

from slackbot.v1.analysis_engine.semantic_layer import (
    TABLES,
    connection_from_env,
    load_table,
)

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-4.1-mini"
STATEMENT_TIMEOUT = "-c statement_timeout=15000"

# SQL that survives PandasAI's rewrite before it runs (see AGENTS.md).
SQL_NOTES = """Notes for the Postgres SQL:
- Group by month with DATE_TRUNC('month', column); never TO_CHAR.
- Cast to NUMERIC before dividing, e.g. ROUND(CAST(x AS NUMERIC) / COUNT(*), 4).
- Write no SQL comments.
- Bound a period with >= its first day and < the first day of the next period."""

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
    """

    kind: Kind
    value: Any
    sql: str | None
    chart_path: str | None = None
    error: str | None = None


class _RecordingAgent(Agent):
    """A PandasAI Agent that keeps every SQL query its generated code runs."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sql_queries: list[str] = []

    def _execute_sql_query(self, query: str) -> pd.DataFrame:
        self.sql_queries.append(query)
        return super()._execute_sql_query(query)


_lock = threading.Lock()
_configured = False
_frames: dict = {}


def _configure() -> None:
    global _configured
    if _configured:
        return
    from pandasai_litellm.litellm import LiteLLM

    load_dotenv()
    os.environ.setdefault("PGOPTIONS", STATEMENT_TIMEOUT)
    matplotlib.use("Agg")
    pai.config.set({"llm": LiteLLM(model=os.environ.get("LLM_MODEL", DEFAULT_MODEL), temperature=0)})
    _configured = True


def _frames_for(tables: list[str]) -> list:
    if not _frames:
        connection = connection_from_env()
        for table in TABLES:
            _frames[table] = load_table(table, connection)
    return [_frames[table] for table in tables]


def build_prompt(question: str, context: str | None = None) -> str:
    """Put the SQL notes and any thread context in front of the question.

    Parameters
    ----------
    question : str
    context : str | None

    Returns
    -------
    str
    """
    parts = [SQL_NOTES]
    if context:
        parts.append(context)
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
    if isinstance(response, ErrorResponse):
        return EngineResult(kind="error", value=None, sql=sql, error="ErrorResponse")
    if isinstance(response, ChartResponse):
        path = os.path.abspath(response.value)
        return EngineResult(kind="chart", value=path, sql=sql, chart_path=path)
    if isinstance(response, DataFrameResponse):
        value = response.value
        if isinstance(value, pd.Series):
            value = value.to_frame()
        return EngineResult(kind="dataframe", value=value, sql=sql)
    if isinstance(response, NumberResponse):
        return EngineResult(kind="number", value=response.value, sql=sql)
    if isinstance(response, StringResponse):
        return EngineResult(kind="string", value=response.value, sql=sql)
    return EngineResult(kind="error", value=None, sql=sql, error=type(response).__name__)


def run(question: str, tables: list[str], context: str | None = None) -> EngineResult:
    """Answer one question with PandasAI over the given tables.

    Calls run one at a time: PandasAI's config and matplotlib are global.

    Parameters
    ----------
    question : str
    tables : list of str
        Names from ``TABLES``.
    context : str | None
        What the thread has already settled.

    Returns
    -------
    EngineResult
    """
    with _lock:
        _configure()
        agent = _RecordingAgent(_frames_for(tables))
        try:
            response = agent.chat(build_prompt(question, context))
        except Exception as exc:  # noqa: BLE001 - any PandasAI, LLM, or DB failure becomes an error reply
            logger.warning("PandasAI failed with %s", type(exc).__name__)
            sql = "\n\n".join(agent.sql_queries) or None
            return EngineResult(kind="error", value=None, sql=sql, error=type(exc).__name__)
        return to_result(response, agent.sql_queries)
