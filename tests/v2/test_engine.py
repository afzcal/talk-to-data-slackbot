import os
from pathlib import Path

import numpy as np
import pandas as pd
import pandasai as pai
import pytest
from pandasai.core.response import (
    ChartResponse,
    DataFrameResponse,
    ErrorResponse,
    NumberResponse,
    StringResponse,
)
from pandasai.data_loader.semantic_layer_schema import SemanticLayerSchema
from pandasai.llm.base import LLM

from slackbot import pandasai_postgres
from slackbot.v2.analysis_engine import engine, pandasai_agent
from slackbot.v2.analysis_engine.engine import EngineRequest, build_prompt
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
CHURN = EngineRequest(
    question="What was the monthly churn rate for paid plans in April 2026?",
    metric="churn_rate",
    definition="Paid subscriptions ending in the month over paid subscriptions active in it.",
    period="April 2026",
    filters=("paid plans",),
)


class FakeRunner:
    """Stands in for the database: counts queries and answers row counts and samples."""

    def __init__(self):
        self.queries = []

    def __call__(self, connection_info, query, params=None):
        self.queries.append(query)
        if "COUNT(*)" in query.upper():
            return pd.DataFrame({"count": [42]})
        return pd.DataFrame({"x": [1, 2]})


class ScriptedLLM(LLM):
    """Returns canned code replies and keeps every prompt it was sent."""

    def __init__(self, replies):
        super().__init__()
        self.replies = list(replies)
        self.prompts = []

    @property
    def type(self):
        return "scripted"

    def call(self, instruction, context=None):
        self.prompts.append(instruction.to_string())
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


@pytest.fixture
def fresh_engine(monkeypatch):
    """Forget any warm-up, and restore PandasAI's config, around a test."""
    saved = pai.config.get()
    pandasai_agent._ready.cache_clear()
    yield
    pandasai_agent._ready.cache_clear()
    pai.config.set(saved.model_dump())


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
    datasets = load_datasets(FAKE_ENV, FakeRunner())
    assert [df.schema.name for df in datasets] == list(TABLES)
    assert not (tmp_path / "datasets").exists()
    assert not (REPO_ROOT / "datasets").exists()


def test_datasets_query_through_the_given_runner_and_count_rows_once():
    runner = FakeRunner()
    users = load_datasets(FAKE_ENV, runner)[0]
    assert users.rows_count == 42
    assert users.rows_count == 42
    assert users.head()["x"].tolist() == [1, 2]
    users.head()
    assert len(runner.queries) == 2


def test_warm_up_patches_pandasai_caps_retries_and_prefetches(monkeypatch, fresh_engine):
    for name, value in FAKE_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    runner = FakeRunner()

    class FakeDatabase:
        def __init__(self, connection):
            self.run = runner

    patched, primed = [], []
    monkeypatch.setattr(pandasai_agent, "Database", FakeDatabase)
    monkeypatch.setattr(pandasai_postgres, "apply", lambda: patched.append(True))
    real_prime = pandasai_agent._prime
    monkeypatch.setattr(pandasai_agent, "_prime", lambda llm: primed.append(llm) or real_prime(llm))

    pandasai_agent.warm_up()
    pandasai_agent.warm_up()

    assert patched == [True]
    assert len(primed) == 1
    assert pai.config.get().max_retries == 1
    assert pai.config.get().llm.model == "gpt-test"
    assert len(runner.queries) == 2 * len(TABLES)
    agent = pandasai_agent.make_agent()
    assert [df.schema.name for df in agent._state.dfs] == list(TABLES)
    assert len(runner.queries) == 2 * len(TABLES)


def test_pandasai_gets_one_retry_with_the_error_and_the_rules_in_every_prompt(fresh_engine):
    frame = pai.DataFrame(pd.DataFrame({"a": [1, 2, 3]}))
    table = frame.schema.name
    bad = f'```python\nresult = {{"type": "number", "value": execute_sql_query("SELECT nope FROM {table}")}}\n```'
    llm = ScriptedLLM([bad])
    pandasai_agent.configure(llm)
    SqlRecordingAgent([frame]).chat(build_prompt(CHURN))
    assert len(llm.prompts) == 2
    assert "nope" in llm.prompts[1]
    for prompt in llm.prompts:
        assert "DATE_TRUNC('month'" in prompt
        assert "CAST(" in prompt


def test_the_retry_can_succeed(fresh_engine):
    frame = pai.DataFrame(pd.DataFrame({"a": [1, 2, 3]}))
    table = frame.schema.name
    bad = f'```python\nresult = {{"type": "number", "value": execute_sql_query("SELECT nope FROM {table}")}}\n```'
    good = (
        f'```python\nresult = {{"type": "number", '
        f'"value": int(execute_sql_query("SELECT SUM(a) AS s FROM {table}").iloc[0, 0])}}\n```'
    )
    pandasai_agent.configure(ScriptedLLM([bad, good]))
    agent = SqlRecordingAgent([frame])
    response = agent.chat(build_prompt(CHURN))
    assert (response.type, response.value) == ("number", 6)
    assert agent.sql == [f"SELECT SUM(a) AS s FROM {table}"]


def test_the_prompt_carries_the_question_terms_and_sql_rules():
    prompt = build_prompt(CHURN)
    assert prompt.startswith(CHURN.question)
    assert "Metric: churn_rate" in prompt
    assert f"Definition: {CHURN.definition}" in prompt
    assert "Period: April 2026" in prompt
    assert "Filters: paid plans" in prompt
    for rule in ("DATE_TRUNC('month'", "never TO_CHAR", "< the first day of the next", "CAST(", "no ROUND", "--"):
        assert rule in prompt
    assert "ratio between 0 and 1" in prompt
    assert "FILTER (WHERE" in prompt and "code only" in prompt


def test_a_follow_up_carries_its_terms_even_when_the_question_is_not_rewritten():
    prompt = build_prompt(EngineRequest("And in May?", "churn_rate", CHURN.definition, "May 2026", ("paid plans",)))
    assert prompt.splitlines()[:5] == [
        "And in May?",
        "Metric: churn_rate",
        f"Definition: {CHURN.definition}",
        "Period: May 2026",
        "Filters: paid plans",
    ]


def test_the_prompt_skips_missing_terms():
    prompt = build_prompt(EngineRequest(question="How many users signed up in 2024?"))
    assert "Metric:" not in prompt and "Filters:" not in prompt
    assert "Definition:" not in prompt and "Period:" not in prompt


def test_tables_and_charts_ask_for_a_dataframe_and_charts_for_no_drawing():
    assert engine.output_type(EngineRequest("q", shape="number")) is None
    assert engine.output_type(EngineRequest("q", shape="table")) == "dataframe"
    assert engine.output_type(EngineRequest("q", shape="chart")) == "dataframe"
    assert "Don't draw" in build_prompt(EngineRequest("q", shape="chart"))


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
        self.calls = []

    def chat(self, query, output_type=None):
        self.calls.append((query, output_type))
        if self.exc:
            raise self.exc
        return self.response


def test_run_question_sends_the_full_prompt_and_returns_the_answer_and_sql(monkeypatch):
    agent = FakeAgent(response=NumberResponse(0.0402, "code"), sql=["SELECT 0.0402"])
    monkeypatch.setattr(pandasai_agent, "make_agent", lambda: agent)
    result = engine.run_question(CHURN)
    assert agent.calls == [(build_prompt(CHURN), None)]
    assert (result.kind, result.value, result.sql) == ("number", 0.0402, "SELECT 0.0402")


def test_run_question_asks_for_a_dataframe_when_charting(monkeypatch):
    agent = FakeAgent(response=DataFrameResponse(pd.DataFrame({"m": [1]}), "code"))
    monkeypatch.setattr(pandasai_agent, "make_agent", lambda: agent)
    engine.run_question(EngineRequest("Plot monthly revenue for 2025.", shape="chart"))
    assert agent.calls[0][1] == "dataframe"


def test_run_question_turns_any_exception_into_an_error_result(monkeypatch):
    agent = FakeAgent(exc=RuntimeError("database down"))
    monkeypatch.setattr(pandasai_agent, "make_agent", lambda: agent)
    result = engine.run_question(CHURN)
    assert result.kind == "error"
    assert "RuntimeError" in result.error


def test_priming_runs_pandasai_once_offline_then_sets_the_real_llm(fresh_engine):
    real = ScriptedLLM(["unused"])
    pandasai_agent._prime(real)
    assert pai.config.get().llm is real
    assert pai.config.get().max_retries == 1
    assert real.prompts == []
