from pathlib import Path

import pandas as pd
import pytest

from slackbot.v1.analysis_engine import semantic_layer
from slackbot.v1.analysis_engine.semantic_layer import (
    TABLES,
    build_schema,
    connection_from_env,
    load_table,
)

FAKE_CONNECTION = {"host": "127.0.0.1", "port": 1, "database": "beam", "user": "reader", "password": "not-a-secret"}


def test_tables_match_semantic_layer_files():
    files = {p.stem for p in semantic_layer.SEMANTIC_LAYER_DIR.glob("*.yaml")}
    assert set(TABLES) == files


def test_connection_from_env_reads_db_variables(monkeypatch):
    for name, value in {"DB_HOST": "h", "DB_PORT": "5432", "DB_NAME": "d", "DB_USER": "u", "DB_PASS": "p"}.items():
        monkeypatch.setenv(name, value)
    assert connection_from_env() == {"host": "h", "port": 5432, "database": "d", "user": "u", "password": "p"}


def test_build_schema_adds_connection_and_keeps_rules():
    schema = build_schema("subscriptions", FAKE_CONNECTION)
    assert schema.name == "subscriptions"
    assert schema.source.type == "postgres"
    assert schema.source.table == "subscriptions"
    assert schema.source.connection.port == 1
    assert "Churn is always read from end_date" in schema.description
    assert [c.name for c in schema.columns][:2] == ["subscription_id", "user_id"]


def test_build_schema_does_not_change_the_yaml_on_disk():
    before = (semantic_layer.SEMANTIC_LAYER_DIR / "users.yaml").read_text()
    build_schema("users", FAKE_CONNECTION)
    assert (semantic_layer.SEMANTIC_LAYER_DIR / "users.yaml").read_text() == before
    assert "connection" not in semantic_layer._spec("users")["source"]


def test_load_table_is_virtual_and_writes_no_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    df = load_table("payments", FAKE_CONNECTION)
    assert df.schema.name == "payments"
    assert hasattr(df, "query_builder")
    assert not Path(tmp_path, "datasets").exists()


def test_row_count_is_queried_once(monkeypatch):
    df = load_table("users", FAKE_CONNECTION)
    queries = []

    def fake_execute(query, params=None):
        queries.append(query)
        return pd.DataFrame({"count": [7]})

    monkeypatch.setattr(df._loader, "execute_query", fake_execute)
    assert df.rows_count == 7
    assert df.rows_count == 7
    assert len(queries) == 1


def test_queries_go_through_the_given_reader():
    calls = []

    def read_sql(connection_info, query, params=None):
        calls.append(query)
        return pd.DataFrame({"count": [42]})

    df = load_table("trials", FAKE_CONNECTION, read_sql=read_sql)
    assert df.rows_count == 42
    assert len(calls) == 1
    assert "trials" in calls[0]


def test_summary_has_the_first_sentence_and_the_columns():
    line = semantic_layer.summary("users")
    assert line.startswith("One row per user who signed up for Beam, from 2022-01-01 through 2026-09-24")
    assert line.endswith("Columns: user_id, signup_date, country, device_type.")
    assert "4.3 million sessions from 29,568 users" in semantic_layer.summary("sessions")


def test_build_schema_rejects_unknown_table():
    with pytest.raises(ValueError):
        build_schema("refunds", FAKE_CONNECTION)
