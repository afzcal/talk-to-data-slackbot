import logging

import pytest
from slack_sdk.errors import SlackApiError

from slackbot.v1 import bot, slack_app
from slackbot.v1.slack_app import (
    WORKING_TEXT,
    create_app,
    handle_event,
    on_hello,
    register,
)


class FakeSlackClient:
    """Records what the app would send to Slack."""

    def __init__(self, upload_error: str | None = None):
        self.posts: list[dict] = []
        self.uploads: list[dict] = []
        self.upload_error = upload_error

    def chat_postMessage(self, **kwargs):
        self.posts.append(kwargs)

    def files_upload_v2(self, **kwargs):
        if self.upload_error:
            raise SlackApiError("upload failed", {"ok": False, "error": self.upload_error})
        self.uploads.append(kwargs)


class FakeApp:
    """Captures the listeners `register` adds, like Bolt's `app.event`."""

    def __init__(self):
        self.listeners = {}

    def event(self, name):
        def decorator(func):
            self.listeners[name] = func
            return func

        return decorator


@pytest.fixture
def answers(monkeypatch):
    calls = []

    def fake_answer(question, thread_id=None, user_id=None):
        calls.append((question, thread_id, user_id))
        return {"text": "8,123", "route": "answer", "sql": "SELECT 1", "chart_path": None}

    monkeypatch.setattr(bot, "answer", fake_answer)
    return calls


MENTION = {"type": "app_mention", "text": "<@UBOT> How many users signed up in 2024?", "user": "U1", "channel": "C1", "ts": "10.1"}


def test_mention_gets_working_note_then_answer_in_its_thread(answers):
    client = FakeSlackClient()
    handle_event(MENTION, client)
    assert answers == [("How many users signed up in 2024?", "C1:10.1", "U1")]
    assert client.posts == [
        {"channel": "C1", "thread_ts": "10.1", "text": WORKING_TEXT},
        {"channel": "C1", "thread_ts": "10.1", "text": "8,123"},
    ]


def test_events_with_bot_id_are_ignored(answers):
    client = FakeSlackClient()
    handle_event({**MENTION, "bot_id": "B1"}, client)
    assert answers == []
    assert client.posts == []


def test_chart_is_uploaded_to_the_thread(monkeypatch, tmp_path):
    chart = tmp_path / "c.png"
    chart.write_bytes(b"png")
    monkeypatch.setattr(
        bot, "answer", lambda q, thread_id=None, user_id=None: {"text": "Here's the chart.", "route": "answer", "sql": None, "chart_path": str(chart)}
    )
    client = FakeSlackClient()
    handle_event(MENTION, client)
    assert client.posts == [{"channel": "C1", "thread_ts": "10.1", "text": WORKING_TEXT}]
    assert client.uploads == [
        {"channel": "C1", "thread_ts": "10.1", "file": str(chart), "filename": "c.png", "initial_comment": "Here's the chart."}
    ]


def test_failed_chart_upload_falls_back_to_text(monkeypatch, tmp_path):
    chart = tmp_path / "c.png"
    chart.write_bytes(b"png")
    monkeypatch.setattr(
        bot, "answer", lambda q, thread_id=None, user_id=None: {"text": "Here's the chart.", "route": "answer", "sql": None, "chart_path": str(chart)}
    )
    client = FakeSlackClient(upload_error="missing_scope")
    handle_event(MENTION, client)
    assert client.posts[-1]["text"].startswith("Here's the chart.")
    assert "couldn't upload" in client.posts[-1]["text"]


def test_register_answers_dms_and_channel_mentions_only(answers):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["message"](event={"text": "hi", "user": "U1", "channel": "C1", "ts": "1.0", "channel_type": "channel"}, client=client)
    app.listeners["app_mention"](event={**MENTION, "channel": "D1"}, client=client)
    assert answers == []
    app.listeners["message"](event={"text": "Revenue in March 2026?", "user": "U1", "channel": "D1", "ts": "2.0", "channel_type": "im"}, client=client)
    app.listeners["app_mention"](event=MENTION, client=client)
    assert [c[1] for c in answers] == ["D1:2.0", "C1:10.1"]


def test_dm_from_the_bot_itself_is_ignored(answers):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["message"](event={"text": "8,123", "bot_id": "B1", "channel": "D1", "ts": "3.0", "channel_type": "im"}, client=client)
    assert answers == []
    assert client.posts == []


def test_hello_logs_connection_count_and_warns_above_one(caplog):
    with caplog.at_level(logging.INFO, logger=slack_app.logger.name):
        on_hello(None, {"type": "hello", "num_connections": 1}, "")
        on_hello(None, {"type": "events_api"}, "")
    assert [r.levelno for r in caplog.records] == [logging.INFO]
    assert "1 open connection" in caplog.records[0].getMessage()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=slack_app.logger.name):
        on_hello(None, {"type": "hello", "num_connections": 2}, "")
    assert [r.levelno for r in caplog.records] == [logging.INFO, logging.WARNING]


def test_create_app_builds_offline_with_listeners():
    app = create_app("xoxb-not-a-real-token", verify_token=False)
    assert len(app._listeners) == 2


def test_run_warms_up_before_connecting(monkeypatch):
    order = []

    class FakeSocketClient:
        def __init__(self):
            self.message_listeners = []

    class FakeHandler:
        def __init__(self, app, app_token):
            order.append(("handler", app_token))
            self.client = FakeSocketClient()

        def start(self):
            order.append(("start", self.client.message_listeners == [on_hello]))

    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-test")
    monkeypatch.setattr(slack_app, "load_dotenv", lambda: None)
    monkeypatch.setattr(bot, "warm_up", lambda: order.append(("warm_up",)))
    monkeypatch.setattr(slack_app, "create_app", lambda token: order.append(("app", token)) or object())
    monkeypatch.setattr(slack_app, "SocketModeHandler", FakeHandler)
    slack_app.run()
    assert order == [("warm_up",), ("app", "xoxb-test"), ("handler", "xapp-test"), ("start", True)]


def test_each_reply_logs_its_time(answers, caplog):
    with caplog.at_level(logging.INFO, logger=slack_app.logger.name):
        handle_event(MENTION, FakeSlackClient())
    assert any("Replied in" in r.getMessage() for r in caplog.records)
