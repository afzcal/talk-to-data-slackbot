import os

import pytest

# Keep tests offline even when a test imports PandasAI before the engine does.
os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("MPLBACKEND", "Agg")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No v2 test may load .env, reach OpenAI, or start the engine process; a test that needs one passes a fake."""
    import litellm
    import pandasai_litellm.litellm

    from slackbot.v2 import env
    from slackbot.v2.analysis_engine import process

    def blocked(*args, **kwargs):
        raise RuntimeError("a test tried to call the real LLM")

    class NoEngine:
        def call(self, message, timeout=None):
            raise RuntimeError("a test tried to start the real engine process")

    monkeypatch.setattr(env, "load", lambda: None)
    monkeypatch.setattr(env, "load_engine_env", lambda: None)
    monkeypatch.setattr(env, "dotenv_file_values", dict)
    monkeypatch.setattr(litellm, "completion", blocked)
    monkeypatch.setattr(pandasai_litellm.litellm, "completion", blocked)
    monkeypatch.setattr(process, "ENGINE", NoEngine())


@pytest.fixture(autouse=True)
def fresh_thread_memory(monkeypatch):
    """Each test starts with empty thread stores."""
    from slackbot.v2.orchestration import thread_state

    for name in ("STORE", "ANSWERS", "PENDING", "REPLIED"):
        monkeypatch.setattr(thread_state, name, thread_state.ThreadStore(getattr(thread_state, name).max_threads))


@pytest.fixture(autouse=True)
def question_log(monkeypatch, tmp_path):
    """Tests write the question log to a temporary folder, never to the repo's logs/."""
    from slackbot.v2.response import logger

    path = tmp_path / "logs" / "v2_questions.jsonl"
    monkeypatch.setattr(logger, "LOG_FILE", path)
    return path
