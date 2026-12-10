import pandas as pd

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.response.formatter import format_reply


def test_whole_numbers_get_thousands_separators():
    reply = format_reply(EngineResult("number", 7420, "SELECT 1"))
    assert reply == {"text": "7,420", "route": "answer", "sql": "SELECT 1", "chart_path": None}


def test_whole_floats_print_without_decimals():
    assert format_reply(EngineResult("number", 123456.0, None))["text"] == "123,456"


def test_other_floats_keep_two_decimals():
    assert format_reply(EngineResult("number", 12.3456, None))["text"] == "12.35"


def test_small_floats_keep_four_decimals():
    assert format_reply(EngineResult("number", 0.04101, None))["text"] == "0.0410"


def test_strings_pass_through():
    reply = format_reply(EngineResult("string", "Most users sign up on Web.", "SELECT 2"))
    assert reply["text"] == "Most users sign up on Web."
    assert reply["route"] == "answer"


def test_dataframes_become_a_code_block_table():
    frame = pd.DataFrame({"method": ["card", "paypal"], "revenue": [1200.0, 340.5]})
    reply = format_reply(EngineResult("dataframe", frame, "SELECT 3"))
    assert reply["text"].startswith("```") and reply["text"].endswith("```")
    assert "method" in reply["text"] and "paypal" in reply["text"]
    assert "1,200" in reply["text"]
    assert reply["sql"] == "SELECT 3"


def test_charts_carry_their_path():
    reply = format_reply(EngineResult("chart", "/abs/exports/charts/c.png", "SELECT 4"))
    assert reply["route"] == "answer"
    assert reply["chart_path"] == "/abs/exports/charts/c.png"
    assert reply["text"]


def test_errors_say_so_without_the_details():
    result = EngineResult("error", None, "SELECT 5", error="RuntimeError: secret host db.internal")
    reply = format_reply(result)
    assert reply["route"] == "error"
    assert "db.internal" not in reply["text"]
    assert reply["sql"] == "SELECT 5"
    assert reply["chart_path"] is None
