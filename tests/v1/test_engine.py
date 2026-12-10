import os

import pandas as pd
import pandasai as pai
import pytest
from pandasai.config import Config, ConfigManager
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
    NumberResponse,
    StringResponse,
)
from pandasai.llm.base import LLM

from slackbot.v1.analysis_engine import engine
from slackbot.v1.analysis_engine.engine import EngineResult, build_prompt, to_result


class FakeLLM(LLM):
    """Returns canned PandasAI code instead of calling OpenAI."""

    def __init__(self, code: str):
        super().__init__()
        self.code = code
        self.prompts: list[str] = []

    @property
    def type(self) -> str:
        return "fake"

    def call(self, instruction, context=None) -> str:
        self.prompts.append(instruction.to_string())
        return f"```python\n{self.code}\n```"


@pytest.fixture
def local_users(monkeypatch):
    """Stand-ins for the database: a local users table and a fake LLM, no network."""
    users = pai.DataFrame(pd.DataFrame({"user_id": [1, 2, 3], "country": ["US", "EU", "India"]}), _table_name="users")
    monkeypatch.setattr(engine, "_configured", True)
    monkeypatch.setattr(engine, "_frames_for", lambda tables: [users])

    def use_llm(code: str) -> FakeLLM:
        llm = FakeLLM(code)
        monkeypatch.setattr(ConfigManager, "_config", Config(llm=llm, save_logs=False))
        return llm

    return use_llm


def test_to_result_number():
    result = to_result(NumberResponse(8123, "code"), ["SELECT COUNT(*) FROM users"])
    assert result == EngineResult(kind="number", value=8123, sql="SELECT COUNT(*) FROM users")


def test_to_result_string_and_joined_sql():
    result = to_result(StringResponse("India has 12%.", "code"), ["SELECT 1", "SELECT 2"])
    assert result.kind == "string"
    assert result.value == "India has 12%."
    assert result.sql == "SELECT 1\n\nSELECT 2"


def test_to_result_dataframe():
    df = pd.DataFrame({"method": ["card"], "revenue": [10.0]})
    result = to_result(DataFrameResponse(df, "code"), [])
    assert result.kind == "dataframe"
    assert result.value.equals(df)
    assert result.sql is None


def test_to_result_chart_gives_absolute_path_without_opening_it():
    result = to_result(ChartResponse("exports/charts/temp_chart_x.png", "code"), ["SELECT 1"])
    assert result.kind == "chart"
    assert result.chart_path == os.path.abspath("exports/charts/temp_chart_x.png")


def test_to_result_error_response():
    result = to_result(ErrorResponse(last_code_executed="code", error="Traceback ..."), [])
    assert result.kind == "error"
    assert result.value is None


def test_build_prompt_adds_sql_notes_and_context():
    prompt = build_prompt("And in May?", context="Earlier: churn in April 2026")
    assert prompt.endswith("Question: And in May?")
    assert "Earlier: churn in April 2026" in prompt
    assert "DATE_TRUNC" in prompt


def test_run_records_sql_and_returns_number(local_users):
    llm = local_users(
        'df = execute_sql_query("SELECT COUNT(*) AS n FROM users")\n'
        'result = {"type": "number", "value": int(df["n"].iloc[0])}'
    )
    result = engine.run("How many users are there?", ["users"])
    assert result == EngineResult(kind="number", value=3, sql="SELECT COUNT(*) AS n FROM users")
    assert "How many users are there?" in llm.prompts[0]
    assert 'table_name="users"' in llm.prompts[0]


def test_run_turns_exceptions_into_error_result(local_users, monkeypatch):
    local_users("result = 1")

    def boom(self, query, output_type=None):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(engine._RecordingAgent, "chat", boom)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "error"
    assert result.error == "RuntimeError"
