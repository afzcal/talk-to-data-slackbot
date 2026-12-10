import os
from pathlib import Path

import numpy as np
import pandas as pd
import pandasai as pai
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
    NumberResponse,
    StringResponse,
)
from pandasai.data_loader.semantic_layer_schema import SemanticLayerSchema

from slackbot.v2.analysis_engine import engine, pandasai_agent
from slackbot.v2.analysis_engine.pandasai_agent import (
    TABLES,
    SqlRecordingAgent,
    db_connection,
    load_datasets,
    schema_spec,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FAKE_ENV = {
    "DB_HOST": "db.example.invalid",
    "DB_PORT": "5432",
    "DB_NAME": "beam",
    "DB_USER": "reader",
    "DB_PASS": "not-a-real-password",
}


def test_db_connection_reads_the_db_variables_with_an_integer_port():
    assert db_connection(FAKE_ENV) == {
        "host": "db.example.invalid",
        "port": 5432,
        "database": "beam",
        "user": "reader",
        "password": "not-a-real-password",
    }


def test_every_semantic_layer_file_becomes_a_valid_schema_with_the_connection():
    connection = db_connection(FAKE_ENV)
    for table in TABLES:
        schema = SemanticLayerSchema(**schema_spec(table, connection))
        assert schema.name == table
        assert schema.source.table == table
        assert schema.source.connection.port == 5432
        assert schema.columns


def test_semantic_layer_files_are_not_changed_by_building_a_spec():
    before = (REPO_ROOT / "semantic_layer" / "users.yaml").read_text()
    spec = schema_spec("users", db_connection(FAKE_ENV))
    spec["source"]["connection"]["password"] = "changed"
    assert (REPO_ROOT / "semantic_layer" / "users.yaml").read_text() == before
    assert "connection" not in schema_spec("users", None)["source"]


def test_datasets_are_built_in_memory_without_writing_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    datasets = load_datasets(FAKE_ENV)
    assert [df.schema.name for df in datasets] == list(TABLES)
    assert not (tmp_path / "datasets").exists()
    assert not (REPO_ROOT / "datasets").exists()


def test_recording_agent_keeps_the_sql_of_the_last_run():
    df = pai.DataFrame(pd.DataFrame({"a": [1, 2, 3]}))
    agent = SqlRecordingAgent([df])
    table = df.schema.name
    first = f'result = {{"type": "number", "value": int(execute_sql_query("SELECT 1 AS x FROM {table}").iloc[0, 0])}}'
    agent.execute_code(first)
    second = f'result = {{"type": "number", "value": int(execute_sql_query("SELECT SUM(a) AS s FROM {table}").iloc[0, 0])}}'
    assert agent.execute_code(second) == {"type": "number", "value": 6}
    assert agent.sql == [f"SELECT SUM(a) AS s FROM {table}"]


def test_number_response_becomes_a_plain_python_number():
    result = engine.to_result(NumberResponse(np.int64(7420), "code"), ["SELECT 1"])
    assert result.kind == "number"
    assert result.value == 7420 and type(result.value) is int
    assert result.sql == "SELECT 1"


def test_string_response():
    result = engine.to_result(StringResponse("India has 12% of users", "code"), [])
    assert (result.kind, result.value, result.sql) == ("string", "India has 12% of users", None)


def test_dataframe_response():
    frame = pd.DataFrame({"method": ["card", "paypal"], "revenue": [100.0, 50.0]})
    result = engine.to_result(DataFrameResponse(frame, "code"), ["SELECT a", "SELECT b"])
    assert result.kind == "dataframe"
    assert result.value.equals(frame)
    assert result.sql == "SELECT a;\n\nSELECT b"


def test_chart_response_gives_an_absolute_png_path():
    result = engine.to_result(ChartResponse("exports/charts/temp_chart_1.png", "code"), ["SELECT 1"])
    assert result.kind == "chart"
    assert os.path.isabs(result.value)
    assert result.value.endswith(os.path.join("exports", "charts", "temp_chart_1.png"))


def test_error_response_is_an_error_result():
    result = engine.to_result(ErrorResponse(error="Traceback: boom"), [])
    assert result.kind == "error"
    assert "boom" in result.error


class FakeAgent:
    def __init__(self, response=None, exc=None, sql=None):
        self.response, self.exc, self.sql = response, exc, sql or []
        self.questions = []

    def chat(self, question):
        self.questions.append(question)
        if self.exc:
            raise self.exc
        return self.response


def test_run_question_returns_the_answer_and_its_sql(monkeypatch):
    agent = FakeAgent(response=NumberResponse(42, "code"), sql=["SELECT 42"])
    monkeypatch.setattr(pandasai_agent, "make_agent", lambda: agent)
    result = engine.run_question("How many?")
    assert agent.questions == ["How many?"]
    assert (result.kind, result.value, result.sql) == ("number", 42, "SELECT 42")


def test_run_question_turns_any_exception_into_an_error_result(monkeypatch):
    agent = FakeAgent(exc=RuntimeError("database down"))
    monkeypatch.setattr(pandasai_agent, "make_agent", lambda: agent)
    result = engine.run_question("How many?")
    assert result.kind == "error"
    assert "RuntimeError" in result.error
