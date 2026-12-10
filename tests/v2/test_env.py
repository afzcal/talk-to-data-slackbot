import os

from slackbot.v2 import env
from slackbot.v2.env import load_engine_env


def test_the_engine_loads_only_database_and_model_settings(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text("V2_SLACK_BOT_TOKEN=xoxb-x\nSLACK_APP_TOKEN=xapp-y\nDB_HOST=db.example.invalid\nOPENAI_API_KEY=sk-test\nLLM_MODEL=gpt-test\n")
    for name in ("V2_SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "DB_HOST", "OPENAI_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(env, "find_dotenv", lambda: str(dotenv))
    load_engine_env.__wrapped__()
    assert os.environ["DB_HOST"] == "db.example.invalid"
    assert os.environ["OPENAI_API_KEY"] == "sk-test" and os.environ["LLM_MODEL"] == "gpt-test"
    assert "V2_SLACK_BOT_TOKEN" not in os.environ and "SLACK_APP_TOKEN" not in os.environ


def test_the_engine_environment_drops_every_slack_variable():
    parent = {"V2_SLACK_BOT_TOKEN": "x", "SLACK_SIGNING_SECRET": "y", "DB_HOST": "h", "PATH": "/bin"}
    assert env.engine_environment(parent) == {"DB_HOST": "h", "PATH": "/bin"}
