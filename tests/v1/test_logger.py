import json

from slackbot.v1.response import logger


def test_each_question_is_one_json_line(tmp_path, monkeypatch):
    path = tmp_path / "logs" / "v1_questions.jsonl"
    monkeypatch.setattr(logger, "LOG_PATH", path)
    logger.log_question({"question": "How many users signed up in 2024?", "route": "answer", "sql": "SELECT 1",
                         "seconds": {"total": 4.2}})
    logger.log_question({"question": "hello", "route": "ask"})
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["question"] for line in lines] == ["How many users signed up in 2024?", "hello"]
    assert lines[0]["sql"] == "SELECT 1" and lines[0]["seconds"]["total"] == 4.2
    assert "time" in lines[0]


def test_a_log_failure_never_breaks_the_reply(tmp_path, monkeypatch):
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    monkeypatch.setattr(logger, "LOG_PATH", blocked / "v1_questions.jsonl")
    logger.log_question({"question": "q"})
