import os

import pytest

# Keep tests offline even when a test imports PandasAI before the engine does.
os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("MPLBACKEND", "Agg")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No v2 test may load .env or reach OpenAI; a test that needs an LLM passes a fake."""
    import litellm
    import pandasai_litellm.litellm

    from slackbot.v2 import env

    def blocked(*args, **kwargs):
        raise RuntimeError("a test tried to call the real LLM")

    monkeypatch.setattr(env, "load", lambda: None)
    monkeypatch.setattr(env, "load_engine_env", lambda: None)
    monkeypatch.setattr(litellm, "completion", blocked)
    monkeypatch.setattr(pandasai_litellm.litellm, "completion", blocked)
