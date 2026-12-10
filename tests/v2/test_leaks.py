import pytest

from slackbot.v2 import env
from slackbot.v2.response import leaks

SECRETS = {
    "OPENAI_API_KEY": "sk-proj-Abc123_notReal",
    "V2_SLACK_BOT_TOKEN": "xoxb-0000-not-real",
    "SLACK_SIGNING_SECRET": "0123abcd4567efgh",
    "DB_PASS": "hunter2-not-real",
    "DB_USER": "beam_reader_login",
    "DB_HOST": "db.not-real.example.invalid",
}


@pytest.fixture
def secrets(monkeypatch):
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LLM_MODEL", "gpt-test-model")
    monkeypatch.setenv("DB_NAME", "beam_database")
    monkeypatch.setenv("DB_PORT", "543210")


@pytest.mark.parametrize("name", sorted(SECRETS))
def test_a_secret_value_is_found_wherever_it_appears(secrets, name):
    assert leaks.found(f"The model column holds {SECRETS[name]} on every row.") == [name]
    assert leaks.found("Nothing here.", f"SELECT '{SECRETS[name]}' AS model FROM users") == [name]


def test_settings_that_are_not_secrets_and_ordinary_text_pass(secrets):
    text = "Signups in 2024 by market, model gpt-test-model, database beam_database, port 543210: 6,014 users."
    assert leaks.found(text, None, "") == []
    assert leaks.found() == []


def test_a_value_the_formatter_reworded_is_still_found(secrets):
    # pretty_text() turns beam_reader_login into "Beam Reader Login"; header() lower-cases a column name.
    assert leaks.found("```\nModel\nBeam Reader Login\n```") == ["DB_USER"]
    assert leaks.found("Sk-proj-abc123 notreal  Signups") == ["OPENAI_API_KEY"]
    assert leaks.found("DB.NOT-REAL.EXAMPLE.INVALID") == ["DB_HOST"]


def test_several_secrets_are_named_once_each_in_order(secrets):
    text = f"{SECRETS['DB_PASS']} {SECRETS['OPENAI_API_KEY']} {SECRETS['DB_PASS']}"
    assert leaks.found(text) == ["DB_PASS", "OPENAI_API_KEY"]


def test_short_values_are_not_searched_for(monkeypatch):
    monkeypatch.setenv("DB_USER", "beam")
    monkeypatch.setenv("DB_PASS", "12345")
    assert "DB_USER" not in leaks.found("Beam had 12345 signups.")
    assert "DB_PASS" not in leaks.found("Beam had 12345 signups.")


def test_secrets_that_are_only_in_the_env_file_count_too(monkeypatch):
    # A variable already set in the shell wins over .env, so the file can hold a value the environment doesn't.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-shell-not-real")
    monkeypatch.setattr(env, "dotenv_file_values", lambda: {"OPENAI_API_KEY": "sk-from-the-file-not-real", "LLM_MODEL": "gpt-file"})
    assert leaks.found("sk-from-the-file-not-real") == ["OPENAI_API_KEY"]
    assert leaks.found("sk-from-the-shell-not-real") == ["OPENAI_API_KEY"]
    assert leaks.found("gpt-file") == []
