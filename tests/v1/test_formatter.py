import numpy as np
import pandas as pd

from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.response.formatter import ERROR_TEXT, MAX_ROWS, format_reply


def test_number_reply_uses_thousands_separators():
    reply = format_reply(EngineResult(kind="number", value=np.int64(8123), sql="SELECT 1"))
    assert reply == {"text": "8,123", "route": "answer", "sql": "SELECT 1", "chart_path": None}


def test_whole_float_shows_as_integer_and_fractions_keep_decimals():
    assert format_reply(EngineResult(kind="number", value=1500.0, sql=None))["text"] == "1,500"
    assert format_reply(EngineResult(kind="number", value=123456.789, sql=None))["text"] == "123,456.79"
    assert format_reply(EngineResult(kind="number", value=0.12345, sql=None))["text"] == "0.1235"


def test_string_reply_is_passed_through():
    reply = format_reply(EngineResult(kind="string", value="Web, with 41% of signups.", sql="SELECT 2"))
    assert reply["text"] == "Web, with 41% of signups."
    assert reply["route"] == "answer"


def test_dataframe_reply_is_a_code_block_capped_at_max_rows():
    df = pd.DataFrame({"month": range(MAX_ROWS + 5), "revenue": [10.5] * (MAX_ROWS + 5)})
    text = format_reply(EngineResult(kind="dataframe", value=df, sql=None))["text"]
    assert text.startswith("```\n") and "```" in text[4:]
    assert f"first {MAX_ROWS} of {MAX_ROWS + 5} rows" in text
    assert text.count("10.5") == MAX_ROWS


def test_chart_reply_carries_the_path():
    reply = format_reply(EngineResult(kind="chart", value="/abs/c.png", sql="SELECT 3", chart_path="/abs/c.png"))
    assert reply["route"] == "answer"
    assert reply["chart_path"] == "/abs/c.png"
    assert reply["text"]


def test_error_reply():
    reply = format_reply(EngineResult(kind="error", value=None, sql=None, error="RuntimeError"))
    assert reply == {"text": ERROR_TEXT, "route": "error", "sql": None, "chart_path": None}
