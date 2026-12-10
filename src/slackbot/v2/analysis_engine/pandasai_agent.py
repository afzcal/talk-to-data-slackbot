"""PandasAI 3.0.0 with Beam's semantic layer, built in memory and warmed up once.

Each table's ``semantic_layer/<table>.yaml`` gets its database connection
from the ``DB_*`` variables and becomes a dataset without ``pai.create()``,
so nothing is written to ``datasets/`` and the password is only ever read
from the environment. Queries run on the engine's own connection pool,
and what doesn't change between questions (row counts, sample rows) is
fetched once, at warm-up.
"""

from slackbot.v2 import env

env.library_defaults()

import copy
import functools
import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path

import pandas as pd
import pandasai as pai
import yaml
from pandasai import Agent
from pandasai.data_loader.semantic_layer_schema import SemanticLayerSchema
from pandasai.data_loader.sql_loader import SQLDatasetLoader
from pandasai.llm.base import LLM
from pandasai_litellm import litellm as pandasai_litellm
from pandasai_litellm.litellm import LiteLLM

from slackbot import pandasai_postgres
from slackbot.v2.analysis_engine import code_check
from slackbot.v2.analysis_engine.database import Database

logger = logging.getLogger(__name__)

TABLES = ("users", "subscriptions", "payments", "sessions", "trials")
SEMANTIC_LAYER = Path(__file__).resolve().parents[4] / "semantic_layer"
DATASET_ORG = "beam-v2"
# The bot retries a failed question once itself, with the error fed back; PandasAI's own retries would stack on that.
MAX_RETRIES = 0
LLM_TIMEOUT_SECONDS = 25


def db_connection(environ: Mapping[str, str]) -> dict:
    """Build the PandasAI connection block from the ``DB_*`` variables.

    Parameters
    ----------
    environ : Mapping[str, str]
        The environment (``os.environ`` in production).

    Returns
    -------
    dict
        host, port (an integer), database, user, and password.
    """
    return {
        "host": environ["DB_HOST"],
        "port": int(environ["DB_PORT"]),
        "database": environ["DB_NAME"],
        "user": environ["DB_USER"],
        "password": environ["DB_PASS"],
    }


@functools.cache
def _read_layer(table: str) -> dict:
    return yaml.safe_load((SEMANTIC_LAYER / f"{table}.yaml").read_text())


def schema_spec(table: str, connection: dict | None) -> dict:
    """Return one table's semantic layer with the connection added.

    Parameters
    ----------
    table : str
        One of ``TABLES``.
    connection : dict or None
        From ``db_connection``; None leaves the source without one.

    Returns
    -------
    dict
        A fresh copy, ready for ``SemanticLayerSchema(**spec)``.
    """
    spec = copy.deepcopy(_read_layer(table))
    if connection is not None:
        spec["source"]["connection"] = dict(connection)
    return spec


class PooledSqlLoader(SQLDatasetLoader):
    """PandasAI's SQL loader with two changes: queries run on ``run_sql``, and rows are counted once.

    PandasAI's own checks and rewrites (``execute_query``) still run first.
    """

    def __init__(self, schema: SemanticLayerSchema, dataset_path: str, run_sql: Callable[..., pd.DataFrame]):
        super().__init__(schema, dataset_path)
        self._run_sql = run_sql
        self._row_count = None

    def _get_loader_function(self, source_type: str) -> Callable[..., pd.DataFrame]:
        return self._run_sql

    def get_row_count(self) -> int:
        """Count the table's rows on first use; the data doesn't change."""
        if self._row_count is None:
            self._row_count = super().get_row_count()
        return self._row_count


def load_datasets(environ: Mapping[str, str], run_sql: Callable[..., pd.DataFrame]) -> list[pai.DataFrame]:
    """Build the five Beam tables as PandasAI datasets, in memory.

    Parameters
    ----------
    environ : Mapping[str, str]
        Holds the ``DB_*`` variables.
    run_sql : callable
        Runs a query: ``Database.run`` in production.

    Returns
    -------
    list of VirtualDataFrame
        One per table, in ``TABLES`` order. Nothing is queried yet.
    """
    connection = db_connection(environ)
    datasets = []
    for table in TABLES:
        schema = SemanticLayerSchema(**schema_spec(table, connection))
        loader = PooledSqlLoader(schema, f"{DATASET_ORG}/{table}", run_sql)
        loader.query_builder.validate_query_builder()
        datasets.append(loader.load())
    return datasets


class SqlRecordingAgent(Agent):
    """A PandasAI Agent that checks its generated code before running it, and keeps the SQL the code ran.

    Attributes
    ----------
    sql : list of str
        The queries of the last code run, as the LLM wrote them.
    retry_reasons : list of str
        Why PandasAI asked the LLM for new code, one entry per regeneration.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sql: list[str] = []
        self.retry_reasons: list[str] = []

    def _regenerate_code_after_error(self, code: str, error: Exception) -> str:
        reason = f"{type(error).__name__}: {error}"[:300]
        self.retry_reasons.append(reason)
        logger.info("PandasAI is regenerating its code: %s", reason)
        return super()._regenerate_code_after_error(code, error)

    def execute_code(self, code: str) -> dict:
        """Check generated code and run it, starting a fresh SQL record for this run.

        Raises
        ------
        code_check.UnsafeCode
            The code reaches outside the data; none of it ran. The engine
            returns it as an error, which uses the bot's one retry.
        """
        self.sql = []
        code_check.check(code)
        return super().execute_code(code)

    def _execute_sql_query(self, query: str) -> pd.DataFrame:
        self.sql.append(query)
        return super()._execute_sql_query(query)


class CountingLiteLLM(LiteLLM):
    """PandasAI's LiteLLM wrapper, keeping the tokens used and the prompts sent since the last ``take_usage``."""

    def __init__(self, model: str, **kwargs):
        super().__init__(model, **kwargs)
        self.tokens = 0
        self.prompts: list[str] = []

    def call(self, instruction, _=None) -> str:
        """Send the prompt as PandasAI does, counting its tokens."""
        prompt = instruction.to_string()
        self.prompts.append(prompt)
        response = pandasai_litellm.completion(
            model=self.model, messages=[{"content": prompt, "role": "user"}], **self.params
        )
        self.tokens += getattr(getattr(response, "usage", None), "total_tokens", 0) or 0
        return response.choices[0].message.content


def take_usage() -> tuple[int, str]:
    """Return the tokens used and the prompts sent to the LLM since the last call, then reset both.

    Returns
    -------
    tuple of (int, str)
        Zero and an empty string when PandasAI's LLM isn't the counting one.
    """
    llm = pai.config.get().llm
    if not isinstance(llm, CountingLiteLLM):
        return 0, ""
    tokens, prompts = llm.tokens, "\n\n=====\n\n".join(llm.prompts)
    llm.tokens, llm.prompts = 0, []
    return tokens, prompts


def configure(llm: LLM) -> None:
    """Point PandasAI at ``llm`` with its own retries off.

    ``pai.config.set`` replaces the whole config, so the LLM and the retry
    cap go in the same call.
    """
    pai.config.set({"llm": llm, "max_retries": MAX_RETRIES})


class _OfflineLLM(LLM):
    """Returns fixed code, so warm-up can run PandasAI once without the network."""

    def __init__(self, code: str):
        super().__init__()
        self._code = code

    @property
    def type(self) -> str:
        return "offline"

    def call(self, instruction, context=None) -> str:
        instruction.to_string()
        return self._code


def _prime(llm: LLM) -> None:
    """Run one offline chat on a tiny local table, then point PandasAI at ``llm``.

    PandasAI's first chat spends about 0.3 seconds on one-time setup
    (compiling its prompt templates, first imports); this moves it out of
    the first question.
    """
    frame = pai.DataFrame(pd.DataFrame({"n": [1, 2, 3]}))
    table = frame.schema.name
    code = (
        f'```python\ndf = execute_sql_query("SELECT SUM(n) AS total FROM {table}")\n'
        'result = {"type": "number", "value": int(df.iloc[0, 0])}\n```'
    )
    configure(_OfflineLLM(code))
    try:
        SqlRecordingAgent([frame]).chat("Warm-up: what is the total of n?")
    finally:
        configure(llm)


@functools.cache
def _ready() -> tuple:
    env.load_engine_env()
    # Importing PandasAI and LiteLLM above loaded the whole .env; nothing Slack may stay before generated code runs.
    env.drop_slack_variables()
    pandasai_postgres.apply()
    _prime(CountingLiteLLM(model=env.llm_model(), timeout=LLM_TIMEOUT_SECONDS))
    database = Database(db_connection(os.environ))
    datasets = tuple(load_datasets(os.environ, database.run))
    rows = {}
    for df in datasets:
        df.head()
        rows[df.schema.name] = df.rows_count
    logger.info("Engine ready: %s", ", ".join(f"{name} {count:,} rows" for name, count in rows.items()))
    return datasets, database


def warm_up() -> None:
    """Patch PandasAI, open the database pool, and fetch row counts and samples, once."""
    _ready()


def make_agent() -> SqlRecordingAgent:
    """Return a fresh agent over all five tables, warming up first if needed."""
    return SqlRecordingAgent(list(_ready()[0]))


def run_sql(sql: str) -> pd.DataFrame:
    """Run one of the bot's own checked queries on the pool, without PandasAI."""
    return _ready()[1].run(None, sql)
