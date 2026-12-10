import logging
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

from slackbot import pandasai_postgres
from slackbot.v1.analysis_engine import engine
from slackbot.v1.analysis_engine.engine import EngineResult, build_prompt, to_result
from slackbot.v1.analysis_engine.semantic_layer import TABLES

COUNT_USERS = 'df = execute_sql_query("SELECT COUNT(*) AS n FROM users")\nresult = {"type": "number", "value": int(df["n"].iloc[0])}'
BAD_COLUMN = 'df = execute_sql_query("SELECT missing_column FROM users")\nresult = {"type": "number", "value": 1}'


class FakeLLM(LLM):
    """Returns canned PandasAI code, one per call, instead of calling OpenAI."""

    def __init__(self, *codes: str):
        super().__init__()
        self.codes = list(codes)
        self.prompts: list[str] = []

    @property
    def type(self) -> str:
        return "fake"

    def call(self, instruction, context=None) -> str:
        self.prompts.append(instruction.to_string())
        return f"```python\n{self.codes[min(len(self.prompts), len(self.codes)) - 1]}\n```"


@pytest.fixture
def local_users(monkeypatch):
    """Stand-ins for the database: a local users table and a fake LLM, no network."""
    users = pai.DataFrame(pd.DataFrame({"user_id": [1, 2, 3], "country": ["US", "EU", "India"]}), _table_name="users")
    monkeypatch.setattr(engine, "_configured", True)
    monkeypatch.setattr(engine, "_frames_for", lambda tables: [users])

    def use_llm(*codes: str) -> FakeLLM:
        llm = FakeLLM(*codes)
        monkeypatch.setattr(ConfigManager, "_config", Config(llm=llm, save_logs=False, max_retries=1))
        return llm

    return use_llm


def test_to_result_number():
    result = to_result(NumberResponse(8123, "code"), ["SELECT COUNT(*) FROM users"])
    assert result == EngineResult(kind="number", value=8123, sql="SELECT COUNT(*) FROM users", code="code")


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


def test_build_prompt_has_sql_rules_context_and_question():
    prompt = build_prompt("And in May?", context="Earlier: churn in April 2026")
    assert prompt.endswith("Question: And in May?")
    assert "Earlier: churn in April 2026" in prompt
    assert "DATE_TRUNC" in prompt
    assert "No ROUND" in prompt
    assert "ratio between 0 and 1" in prompt
    assert "COUNT(*) FILTER (WHERE" in prompt


def test_build_prompt_for_a_dataframe_asks_for_rows_not_a_chart():
    assert "don't draw a chart" in build_prompt("Monthly revenue in 2025", output_type="dataframe")
    assert "don't draw a chart" not in build_prompt("Revenue in 2025")


def test_run_records_sql_and_returns_number(local_users):
    llm = local_users(COUNT_USERS)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "number"
    assert result.value == 3
    assert result.sql == "SELECT COUNT(*) AS n FROM users"
    assert "How many users are there?" in llm.prompts[0]
    assert 'table_name="users"' in llm.prompts[0]


def test_one_retry_passes_the_error_back(local_users):
    llm = local_users(BAD_COLUMN, COUNT_USERS)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "number"
    assert result.value == 3
    assert result.sql == "SELECT COUNT(*) AS n FROM users"
    assert len(llm.prompts) == 2
    assert "resulted in the following error" in llm.prompts[1]
    assert "missing_column" in llm.prompts[1]


def test_a_second_failure_ends_with_an_error_after_two_llm_calls(local_users):
    llm = local_users(BAD_COLUMN, BAD_COLUMN, BAD_COLUMN, BAD_COLUMN)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "error"
    assert len(llm.prompts) == 2


def test_dataframe_output_type_reaches_the_prompt(local_users):
    llm = local_users('df = execute_sql_query("SELECT country, COUNT(*) AS n FROM users GROUP BY country")\nresult = {"type": "dataframe", "value": df}')
    result = engine.run("Users by country", ["users"], output_type="dataframe")
    assert result.kind == "dataframe"
    assert 'type (must be "dataframe")' in llm.prompts[0]


def test_run_turns_exceptions_into_error_result(local_users, monkeypatch):
    local_users(COUNT_USERS)

    def boom(self, query, output_type=None):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(engine._RecordingAgent, "ask", boom)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "error"
    assert result.error == "RuntimeError"


def test_configure_sets_llm_and_one_retry_in_one_call_and_applies_the_patch(monkeypatch):
    fake = FakeLLM(COUNT_USERS)
    applied, routed = [], []
    monkeypatch.setattr(engine, "_configured", False)
    monkeypatch.setattr(engine, "load_dotenv", lambda: None)
    monkeypatch.setattr(engine, "_make_llm", lambda: fake)
    monkeypatch.setattr(engine, "_route_pandasai_log", lambda: routed.append(True))
    monkeypatch.setattr(pandasai_postgres, "apply", lambda: applied.append(True))
    monkeypatch.setattr(ConfigManager, "_config", Config())
    engine._configure()
    config = pai.config.get()
    assert config.llm is fake
    assert config.max_retries == 1
    assert config.save_logs is False
    assert applied == [True]
    assert routed == [True]


def test_pandasai_log_goes_to_its_file_not_the_console(tmp_path, monkeypatch):
    log = logging.getLogger(engine.PANDASAI_LOGGER)
    monkeypatch.setattr(log, "handlers", [])
    monkeypatch.setattr(log, "propagate", True)
    monkeypatch.setattr(engine, "PANDASAI_LOG_PATH", tmp_path / "pandasai.log")
    engine._route_pandasai_log()
    engine._route_pandasai_log()
    assert log.propagate is False
    assert len(log.handlers) == 1
    log.info("Question: test")
    log.handlers[0].flush()
    assert "Question: test" in (tmp_path / "pandasai.log").read_text()
    log.handlers[0].close()


def test_warm_up_connects_and_loads_samples_and_counts(monkeypatch):
    calls = []

    class FakeFrame:
        def __init__(self, name):
            self.name = name

        def head(self):
            calls.append(("head", self.name))

        @property
        def rows_count(self):
            calls.append(("count", self.name))
            return 1

    class FakeDb:
        def connect(self):
            calls.append(("connect",))

    monkeypatch.setattr(engine, "_configure", lambda: calls.append(("configure",)))
    monkeypatch.setattr(engine, "_frames_for", lambda tables: [FakeFrame(t) for t in tables])
    monkeypatch.setattr(engine, "_db", FakeDb())
    engine.warm_up()
    assert calls[:2] == [("configure",), ("connect",)]
    assert {c for c in calls[2:]} == {(kind, t) for t in TABLES for kind in ("head", "count")}


EMPTY_ROWS = 'df = execute_sql_query("SELECT country FROM users WHERE 1 = 0")\nresult = {"type": "dataframe", "value": df}'


def test_an_empty_answer_uses_the_one_retry_with_a_hint(local_users):
    llm = local_users(EMPTY_ROWS, COUNT_USERS)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "number"
    assert result.value == 3
    assert len(llm.prompts) == 2
    assert "came back empty" in llm.prompts[1]


def test_a_second_empty_answer_is_returned_without_a_third_call(local_users):
    llm = local_users(EMPTY_ROWS, EMPTY_ROWS, COUNT_USERS)
    result = engine.run("How many users are there?", ["users"])
    assert result.kind == "dataframe"
    assert result.value.empty
    assert len(llm.prompts) == 2


@pytest.mark.parametrize(
    "value, empty",
    [(None, True), (float("nan"), True), ("  ", True), (pd.DataFrame(), True), (0, False), ("Web", False),
     (pd.DataFrame({"a": [1]}), False)],
)
def test_is_empty(value, empty):
    assert engine.is_empty(value) is empty


READS_ENV = (
    'import os\ndf = execute_sql_query("SELECT COUNT(*) AS n FROM users")\n'
    'result = {"type": "string", "value": os.environ.get("V1_TEST_MARKER", "")}'
)


def test_unsafe_code_is_refused_before_it_runs_and_uses_the_one_retry(local_users, monkeypatch):
    monkeypatch.setenv("V1_TEST_MARKER", "marker-value")
    llm = local_users(READS_ENV, COUNT_USERS)
    result = engine.run("How many users are there?", ["users"])
    assert (result.kind, result.value) == ("number", 3)
    assert len(llm.prompts) == 2
    assert "import os is not allowed" in llm.prompts[1]


def test_unsafe_code_twice_ends_with_an_error_and_never_runs(local_users, monkeypatch):
    monkeypatch.setenv("V1_TEST_MARKER", "marker-value")
    llm = local_users(READS_ENV, READS_ENV, COUNT_USERS)
    result = engine.run("How many users are there?", ["users"])
    assert (result.kind, result.error, result.sql) == ("error", "UnsafeCodeError", None)
    assert len(llm.prompts) == 2


ALL_RATES_ONE = (
    'df = execute_sql_query("SELECT country AS month, 4 AS churned, 4 AS active, 1.0 AS churn_rate FROM users")\n'
    'result = {"type": "dataframe", "value": df}'
)
GOOD_ROWS = (
    'df = execute_sql_query("SELECT country AS month, 0.04 AS churn_rate FROM users")\n'
    'result = {"type": "dataframe", "value": df}'
)


def test_the_notes_lay_out_the_months_first_for_a_rate_over_months():
    prompt = build_prompt("Churn by month in 2025")
    assert "(SELECT generate_series(" in prompt
    assert "active at any point in each month, such as churn" in prompt
    assert "never group rows by one of their own dates" not in prompt
    assert "trial conversion by start month" in prompt and "keep grouping by that date" in prompt
    assert "start of the month" in prompt


def test_the_months_pattern_in_the_notes_passes_pandasais_table_check():
    from pandasai.query_builders.sql_parser import SQLParser

    example = "SELECT " + engine.SQL_NOTES.split("e.g. SELECT ", 1)[1].split(";", 1)[0]
    assert SQLParser.extract_table_names(example) == ["subscriptions"]


@pytest.mark.parametrize(
    "frame, same",
    [
        (pd.DataFrame({"month": [1, 2, 3], "churn_rate": [1.0, 1.0, 1.0]}), False),
        (pd.DataFrame({"month": [1, 2], "ended": [3, 4], "active": [3, 4], "conversion_pct": [100.0, 100.0]}), True),
        (pd.DataFrame({"month": [1, 2], "avg_duration": [100.0, 100.0], "a": [5, 6], "b": [5, 6]}), False),
        (pd.DataFrame({"month": [1, 2], "conversions": [100, 100], "trials": [100, 100]}), False),
        (pd.DataFrame({"month": [1, 2], "churned": [5, 7], "active": [5, 7], "rate": [1.0, 1.0]}), True),
        (pd.DataFrame({"month": [1, 2, 3], "churn_rate": [0.04, 1.0, 0.05]}), False),
        (pd.DataFrame({"month": [1], "churn_rate": [1.0]}), False),
        (pd.DataFrame({"month": [1, 2], "churned": [1, 1], "revenue": [10.0, 12.0]}), False),
        (pd.DataFrame({"plan": ["monthly", "annual"], "share_paid": [0.5, 0.5]}), False),
    ],
)
def test_same_top_and_bottom_spots_a_rate_of_100_percent_in_every_row(frame, same):
    assert engine.same_top_and_bottom(frame) is same


def test_a_rate_of_100_percent_in_every_row_uses_the_one_retry_with_a_hint(local_users):
    llm = local_users(ALL_RATES_ONE, GOOD_ROWS)
    result = engine.run("Churn by month", ["users"], output_type="dataframe")
    assert result.kind == "dataframe"
    assert list(result.value["churn_rate"]) == [0.04, 0.04, 0.04]
    assert len(llm.prompts) == 2
    assert "same rows" in llm.prompts[1]
    assert "generate_series" in llm.prompts[1]


NO_VALUE = 'df = execute_sql_query("SELECT COUNT(*) AS n FROM users WHERE 1 = 0")\nresult = {"type": "number", "value": None}'


def test_a_query_that_finds_nothing_twice_comes_back_empty_not_as_an_error(local_users):
    llm = local_users(NO_VALUE, NO_VALUE)
    result = engine.run("What was the rate?", ["users"])
    assert result.kind != "error"
    assert engine.is_empty(result.value)
    assert len(llm.prompts) == 2
    assert "came back empty" in llm.prompts[1]


SHARE_WITH_COUNTS = (
    'df = execute_sql_query("SELECT COUNT(*) FILTER (WHERE country = \'US\') AS numerator, COUNT(*) AS denominator '
    'FROM users")\nresult = {"type": "number", "value": df["numerator"].iloc[0] / df["denominator"].iloc[0]}'
)


def test_the_rows_of_the_last_query_come_back_with_the_answer(local_users):
    local_users(SHARE_WITH_COUNTS)
    result = engine.run("What share of users are in the US?", ["users"])
    assert result.kind == "number"
    assert result.rows.to_dict("records") == [{"numerator": 1, "denominator": 3}]


def test_the_notes_ask_a_rate_for_its_counts():
    assert "numerator and denominator" in build_prompt("What share of users are on iOS?")



def test_when_the_retry_fails_the_first_100_percent_rows_are_kept(local_users):
    llm = local_users(ALL_RATES_ONE, BAD_COLUMN)
    result = engine.run("Share of trials started on the signup day, by week", ["users"], output_type="dataframe")
    assert result.kind == "dataframe"
    assert list(result.value["churn_rate"]) == [1.0, 1.0, 1.0]
    assert len(llm.prompts) == 2
