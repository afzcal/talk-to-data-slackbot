import logging
from typing import ClassVar

import pytest
from slack_sdk.errors import SlackApiError

from slackbot.v2 import bot, slack_app


class FakeClient:
    """Records Slack Web API calls instead of making them."""

    def __init__(self, upload_error=None):
        self.calls = []
        self.upload_error = upload_error

    def chat_postMessage(self, **kwargs):
        self.calls.append(("post", kwargs))
        return {"ts": "working.ts"}

    def chat_update(self, **kwargs):
        self.calls.append(("update", kwargs))
        return {"ts": kwargs["ts"]}

    def files_upload_v2(self, **kwargs):
        self.calls.append(("upload", kwargs))
        if self.upload_error:
            raise self.upload_error
        return {"ok": True}


MENTION = {
    "type": "app_mention",
    "text": "<@U0BOT> How many users signed up in 2024?",
    "user": "U42",
    "channel": "C1",
    "ts": "100.1",
}


def reply(text="7,420", route="answer", chart_path=None):
    return {"text": text, "route": route, "sql": "SELECT 1", "chart_path": chart_path}


def test_a_mention_gets_working_on_it_then_the_answer_in_its_thread():
    client = FakeClient()
    asked = []

    def answer(question, thread_id, user_id):
        asked.append((question, thread_id, user_id))
        return reply()

    slack_app.handle_event(MENTION, client, answer)
    assert asked == [("How many users signed up in 2024?", "C1:100.1", "U42")]
    assert client.calls == [
        ("post", {"channel": "C1", "thread_ts": "100.1", "text": slack_app.WORKING_TEXT}),
        ("update", {"channel": "C1", "ts": "working.ts", "text": "7,420"}),
    ]


def test_a_direct_message_is_answered_in_its_thread():
    client = FakeClient()
    event = {"type": "message", "channel_type": "im", "text": "hi", "user": "U42", "channel": "D1", "ts": "5.5"}
    slack_app.handle_event(event, client, lambda q, t, u: reply("hello"))
    assert client.calls[0][1]["thread_ts"] == "5.5"
    assert client.calls[-1] == ("update", {"channel": "D1", "ts": "working.ts", "text": "hello"})


@pytest.mark.parametrize("event_type", ["app_mention", "message"])
def test_events_with_a_bot_id_are_ignored(event_type):
    client = FakeClient()
    event = {**MENTION, "type": event_type, "channel_type": "im", "bot_id": "B1"}

    def answer(*args):
        raise AssertionError("answered a bot")

    slack_app.handle_event(event, client, answer)
    assert client.calls == []


def test_a_chart_is_uploaded_into_the_thread():
    client = FakeClient()
    slack_app.handle_event(MENTION, client, lambda q, t, u: reply("Here's the chart.", chart_path="/tmp/c.png"))
    assert client.calls[-1] == (
        "upload",
        {"channel": "C1", "thread_ts": "100.1", "file": "/tmp/c.png", "title": "Chart"},
    )


def test_a_failed_chart_upload_says_so_in_the_thread():
    client = FakeClient(upload_error=SlackApiError("missing_scope", {"error": "missing_scope"}))
    slack_app.handle_event(MENTION, client, lambda q, t, u: reply("Here's the chart.", chart_path="/tmp/c.png"))
    assert client.calls[-1] == (
        "post",
        {"channel": "C1", "thread_ts": "100.1", "text": slack_app.CHART_FAILED_TEXT},
    )


def test_an_unexpected_failure_still_replies():
    client = FakeClient()

    def answer(*args):
        raise ValueError("boom")

    slack_app.handle_event(MENTION, client, answer)
    assert client.calls[-1] == (
        "update",
        {"channel": "C1", "ts": "working.ts", "text": slack_app.FAILED_TEXT},
    )


def test_hello_logs_the_connection_count(caplog):
    with caplog.at_level(logging.INFO, logger=slack_app.logger.name):
        slack_app.on_hello({"type": "hello", "num_connections": 1})
    assert "1 open connection" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_hello_warns_above_one_connection(caplog):
    with caplog.at_level(logging.INFO, logger=slack_app.logger.name):
        slack_app.on_hello({"type": "hello", "num_connections": 2})
    assert [r for r in caplog.records if r.levelno == logging.WARNING]


def test_other_socket_messages_are_not_logged(caplog):
    with caplog.at_level(logging.INFO, logger=slack_app.logger.name):
        slack_app.on_hello({"type": "events_api"})
    assert caplog.text == ""


class FakeApp:
    instances: ClassVar[list] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.handlers = {}
        FakeApp.instances.append(self)

    def event(self, name):
        def register(func):
            self.handlers[name] = func
            return func

        return register


class FakeSocketClient:
    def __init__(self):
        self.message_listeners = []


class FakeHandler:
    instances: ClassVar[list] = []

    def __init__(self, app, app_token):
        self.app, self.app_token = app, app_token
        self.client = FakeSocketClient()
        self.started = False
        FakeHandler.instances.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def package_logger(monkeypatch):
    """The bot's "slackbot" logger, restored after the test."""
    log = logging.getLogger("slackbot")
    monkeypatch.setattr(log, "handlers", [])
    monkeypatch.setattr(log, "level", logging.NOTSET)
    monkeypatch.setattr(log, "propagate", True)
    return log


def test_run_connects_as_r2v2_with_the_v2_tokens_only(monkeypatch, package_logger):
    for name, value in {
        "V2_SLACK_BOT_TOKEN": "xoxb-v2",
        "V2_SLACK_APP_TOKEN": "xapp-v2",
        "SLACK_BOT_TOKEN": "xoxb-v1",
        "SLACK_APP_TOKEN": "xapp-v1",
        "SLACK_SIGNING_SECRET": "v1-secret",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(slack_app, "load_dotenv", lambda: None)
    monkeypatch.setattr(slack_app, "App", FakeApp)
    monkeypatch.setattr(slack_app, "SocketModeHandler", FakeHandler)

    slack_app.run()

    app, handler = FakeApp.instances[-1], FakeHandler.instances[-1]
    assert app.kwargs["token"] == "xoxb-v2"
    assert app.kwargs["signing_secret"] == ""
    assert handler.app is app and handler.app_token == "xapp-v2"
    assert handler.started
    assert set(app.handlers) == {"app_mention", "message"}
    assert len(handler.client.message_listeners) == 1

    monkeypatch.setattr(bot, "answer", lambda q, t=None, u=None: reply(f"answered: {q}"))
    client = FakeClient()
    app.handlers["app_mention"](event=MENTION, client=client)
    assert client.calls[-1][1]["text"] == "answered: How many users signed up in 2024?"


def test_run_logs_to_the_console_without_taking_over_the_root_logger(monkeypatch, package_logger):
    monkeypatch.setenv("V2_SLACK_BOT_TOKEN", "xoxb-v2")
    monkeypatch.setenv("V2_SLACK_APP_TOKEN", "xapp-v2")
    monkeypatch.setattr(slack_app, "load_dotenv", lambda: None)
    monkeypatch.setattr(slack_app, "App", FakeApp)
    monkeypatch.setattr(slack_app, "SocketModeHandler", FakeHandler)
    root_handlers = list(logging.getLogger().handlers)

    slack_app.run()
    slack_app.run()

    assert logging.getLogger().handlers == root_handlers
    assert len(package_logger.handlers) == 1
    assert package_logger.level == logging.INFO
    assert package_logger.propagate is False
