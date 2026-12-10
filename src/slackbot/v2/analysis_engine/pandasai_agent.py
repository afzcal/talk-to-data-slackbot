"""PandasAI 3.0.0 with Beam's semantic layer, built in memory.

Each table's ``semantic_layer/<table>.yaml`` gets its database connection
from the ``DB_*`` variables and becomes a dataset without ``pai.create()``,
so nothing is written to ``datasets/`` and the password is only ever read
from the environment.
"""

import os

# Before PandasAI and LiteLLM are imported: no telemetry ping, no remote
# price list, and charts drawn without a GUI (Slack handlers run in threads).
os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("MPLBACKEND", "Agg")

import copy
import functools
from collections.abc import Mapping
from pathlib import Path

import pandas as pd
import pandasai as pai
import yaml
from dotenv import load_dotenv
from pandasai import Agent
from pandasai.data_loader.loader import DatasetLoader
from pandasai.data_loader.semantic_layer_schema import SemanticLayerSchema
from pandasai_litellm.litellm import LiteLLM

TABLES = ("users", "subscriptions", "payments", "sessions", "trials")
SEMANTIC_LAYER = Path(__file__).resolve().parents[4] / "semantic_layer"
DATASET_ORG = "beam-v2"
DEFAULT_MODEL = "gpt-4.1-mini"


def db_connection(env: Mapping[str, str]) -> dict:
    """Build the PandasAI connection block from the ``DB_*`` variables.

    Parameters
    ----------
    env : Mapping[str, str]
        The environment (``os.environ`` in production).

    Returns
    -------
    dict
        host, port (an integer), database, user, and password.
    """
    return {
        "host": env["DB_HOST"],
        "port": int(env["DB_PORT"]),
        "database": env["DB_NAME"],
        "user": env["DB_USER"],
        "password": env["DB_PASS"],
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


def load_datasets(env: Mapping[str, str]) -> list[pai.DataFrame]:
    """Build the five Beam tables as PandasAI datasets, in memory.

    Parameters
    ----------
    env : Mapping[str, str]
        Holds the ``DB_*`` variables.

    Returns
    -------
    list of VirtualDataFrame
        One per table, in ``TABLES`` order. Nothing is queried until a
        question is asked.
    """
    connection = db_connection(env)
    return [
        DatasetLoader.create_loader_from_schema(
            SemanticLayerSchema(**schema_spec(table, connection)), f"{DATASET_ORG}/{table}"
        ).load()
        for table in TABLES
    ]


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


@functools.cache
def _ready_datasets() -> tuple:
    load_dotenv()
    pai.config.set({"llm": LiteLLM(model=os.environ.get("LLM_MODEL") or DEFAULT_MODEL)})
    return tuple(load_datasets(os.environ))


def make_agent() -> SqlRecordingAgent:
    """Return a fresh agent over all five tables, configured on first use."""
    return SqlRecordingAgent(list(_ready_datasets()))
