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
from pandasai_litellm.litellm import LiteLLM

from slackbot import pandasai_postgres
from slackbot.v2.analysis_engine.database import Database

logger = logging.getLogger(__name__)

TABLES = ("users", "subscriptions", "payments", "sessions", "trials")
SEMANTIC_LAYER = Path(__file__).resolve().parents[4] / "semantic_layer"
DATASET_ORG = "beam-v2"
MAX_RETRIES = 1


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
    """A PandasAI Agent that keeps the SQL its generated code ran.

    Attributes
    ----------
    sql : list of str
        The queries of the last code run, as the LLM wrote them.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sql: list[str] = []

    def execute_code(self, code: str) -> dict:
        """Run generated code, starting a fresh SQL record for this run."""
        self.sql = []
        return super().execute_code(code)

    def _execute_sql_query(self, query: str) -> pd.DataFrame:
        self.sql.append(query)
        return super()._execute_sql_query(query)


def configure(llm: LLM) -> None:
    """Point PandasAI at ``llm`` with one retry after an error.

    ``pai.config.set`` replaces the whole config, so the LLM and the retry
    cap go in the same call.
    """
    pai.config.set({"llm": llm, "max_retries": MAX_RETRIES})


@functools.cache
def _ready() -> tuple:
    env.load()
    pandasai_postgres.apply()
    configure(LiteLLM(model=env.llm_model()))
    database = Database(db_connection(os.environ))
    datasets = tuple(load_datasets(os.environ, database.run))
    rows = {}
    for df in datasets:
        df.head()
        rows[df.schema.name] = df.rows_count
    logger.info("Engine ready: %s", ", ".join(f"{name} {count:,} rows" for name, count in rows.items()))
    return datasets


def warm_up() -> None:
    """Patch PandasAI, open the database pool, and fetch row counts and samples, once."""
    _ready()


def make_agent() -> SqlRecordingAgent:
    """Return a fresh agent over all five tables, warming up first if needed."""
    return SqlRecordingAgent(list(_ready()))
