"""Semantic Layer: Beam's tables as PandasAI datasets, built in memory from ``semantic_layer/*.yaml``.

The connection is added from the ``DB_*`` variables at load time, so the password never
lands on disk: no ``pai.create()`` and no ``datasets/`` folder.
"""

import copy
import os
import re
from functools import cache
from pathlib import Path

import yaml
from pandasai.data_loader.loader import DatasetLoader
from pandasai.data_loader.semantic_layer_schema import SemanticLayerSchema

REPO_ROOT = Path(__file__).resolve().parents[4]
SEMANTIC_LAYER_DIR = REPO_ROOT / "semantic_layer"
TABLES = ("users", "subscriptions", "payments", "sessions", "trials")
DATASET_ORG = "beam-v1"


@cache
def _spec(table: str) -> dict:
    if table not in TABLES:
        raise ValueError(f"Unknown table: {table}")
    return yaml.safe_load((SEMANTIC_LAYER_DIR / f"{table}.yaml").read_text())


def summary(table: str) -> str:
    """One line for the router: the table description's first sentence and its columns.

    Parameters
    ----------
    table : str
        One of ``TABLES``.

    Returns
    -------
    str
    """
    spec = _spec(table)
    first_sentence = re.split(r"(?<=\.)\s", spec["description"].strip(), maxsplit=1)[0]
    columns = ", ".join(column["name"] for column in spec["columns"])
    return f"{first_sentence} Columns: {columns}."


def connection_from_env() -> dict:
    """Read the database login from the ``DB_*`` environment variables.

    Returns
    -------
    dict
        ``host``, ``port`` (int), ``database``, ``user``, and ``password``.
    """
    return {
        "host": os.environ["DB_HOST"],
        "port": int(os.environ["DB_PORT"]),
        "database": os.environ["DB_NAME"],
        "user": os.environ["DB_USER"],
        "password": os.environ["DB_PASS"],
    }


def build_schema(table: str, connection: dict) -> SemanticLayerSchema:
    """Build one table's PandasAI schema with its connection, in memory.

    Parameters
    ----------
    table : str
        One of ``TABLES``.
    connection : dict
        As returned by ``connection_from_env``.

    Returns
    -------
    SemanticLayerSchema
    """
    spec = copy.deepcopy(_spec(table))
    spec["source"]["connection"] = connection
    return SemanticLayerSchema(**spec)


def load_table(table: str, connection: dict, read_sql=None):
    """Return a PandasAI virtual dataframe for one table; no query runs until it's used.

    PandasAI counts each table's rows every time it builds a prompt. The data doesn't
    change, so the count is cached per table, which saves five queries per question.

    Parameters
    ----------
    table : str
        One of ``TABLES``.
    connection : dict
        As returned by ``connection_from_env``.
    read_sql : callable, optional
        Runs the table's queries in place of PandasAI's connector, with its signature
        ``(connection_info, query, params)``. PandasAI still rewrites and safety-checks
        each query first.

    Returns
    -------
    pandasai.VirtualDataFrame
    """
    schema = build_schema(table, connection)
    loader = DatasetLoader.create_loader_from_schema(schema, f"{DATASET_ORG}/{table}")
    loader.get_row_count = cache(loader.get_row_count)
    if read_sql is not None:
        loader._get_loader_function = lambda source_type: read_sql
    return loader.load()
