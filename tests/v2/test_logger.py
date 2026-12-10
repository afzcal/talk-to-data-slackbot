import json

from slackbot.v2.response import logger


def test_each_question_is_one_json_line_with_its_time(tmp_path, monkeypatch):
    monkeypatch.setattr(logger, "LOG_FILE", tmp_path / "logs" / "v2_questions.jsonl")
    logger.log_question({"question": "What was revenue in March 2026?", "route": "answer", "seconds": {"total": 2.1}})
    logger.log_question({"question": "héllo", "route": "ask", "odd": {1, 2}})
    first, second = [json.loads(line) for line in logger.LOG_FILE.read_text().splitlines()]
    assert first["question"] == "What was revenue in March 2026?" and first["seconds"] == {"total": 2.1}
    assert first["time"][:4].isdigit() and "T" in first["time"]
    assert second["question"] == "héllo" and "héllo" in logger.LOG_FILE.read_text()


def test_a_log_that_cannot_be_written_does_not_stop_the_answer(tmp_path, monkeypatch, caplog):
    blocker = tmp_path / "logs"
    blocker.write_text("a file where the folder should be")
    monkeypatch.setattr(logger, "LOG_FILE", blocker / "v2_questions.jsonl")
    logger.log_question({"question": "q"})
    assert "Couldn't write the question log" in caplog.text
