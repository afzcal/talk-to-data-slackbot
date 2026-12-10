import pytest

from slackbot.v1 import llm


@pytest.fixture(autouse=True)
def no_real_llm_calls(monkeypatch):
    """Tests run offline: any LLM call that a test didn't replace fails, and callers fall back."""

    def refuse(*args, **kwargs):
        raise RuntimeError("no real LLM calls in tests")

    monkeypatch.setattr(llm, "complete_json", refuse)
    monkeypatch.setattr(llm, "warm_up", refuse)


@pytest.fixture(autouse=True)
def question_log_in_tmp(monkeypatch, tmp_path):
    """Keep the question log out of the repo's logs/ folder."""
    from slackbot.v1.response import logger

    monkeypatch.setattr(logger, "LOG_PATH", tmp_path / "v1_questions.jsonl")
    return tmp_path / "v1_questions.jsonl"
