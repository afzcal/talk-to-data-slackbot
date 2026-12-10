import logging
import threading
import time
from typing import ClassVar

import pytest
from slack_sdk.errors import SlackApiError

from slackbot.v2 import bot, slack_app
from slackbot.v2.intake.rate_limit import RateLimiter
from slackbot.v2.orchestration import thread_state
from slackbot.v2.orchestration.thread_state import ThreadState, ThreadStateStore

STATE = ThreadState(metric="signups", definition="Users whose signup_date falls in the period.", period="2024", unit="count")
IDENTITY = {"user_id": "U_R2V2", "bot_id": "B_R2V2"}


class FakeClient:
    """Records Slack Web API calls instead of making them."""

    def __init__(self, upload_error=None, replies=None, replies_error=None):
        self.calls = []
        self.upload_error = upload_error
        self.replies = replies or []
        self.replies_error = replies_error
        self._lock = threading.Lock()

    def _record(self, name, kwargs):
        with self._lock:
            self.calls.append((name, kwargs))

    def chat_postMessage(self, **kwargs):
        self._record("post", kwargs)
        return {"ts": "working.ts"}

    def chat_update(self, **kwargs):
        self._record("update", kwargs)
        return {"ts": kwargs["ts"]}

    def files_upload_v2(self, **kwargs):
        self._record("upload", kwargs)
        if self.upload_error:
            raise self.upload_error
        return {"ok": True}

    def conversations_replies(self, **kwargs):
        self._record("replies", kwargs)
        if self.replies_error:
            raise self.replies_error
        return {"messages": self.replies}


MENTION = {
    "type": "app_mention",
    "text": "<@U0BOT> How many users signed up in 2024?",
    "user": "U42",
    "channel": "C1",
    "ts": "100.1",
}
FOLLOW_UP = {**MENTION, "text": "<@U0BOT> And in 2025?", "ts": "100.9", "thread_ts": "100.1"}


def reply(text="7,420", route="answer", chart_path=None):
    return {"text": text, "route": route, "sql": "SELECT 1", "chart_path": chart_path}


@pytest.fixture
def store(monkeypatch):
    fresh = ThreadStateStore()
    monkeypatch.setattr(thread_state, "STORE", fresh)
    return fresh


def handle(event, client, answer, **kwargs):
    """handle_event with a fresh rate limit and the working message posted up front, for exact call lists."""
    kwargs.setdefault("limiter", RateLimiter())
    kwargs.setdefault("working_delay", None)
    slack_app.handle_event(event, client, answer, **kwargs)


def test_a_mention_gets_working_on_it_then_the_answer_in_its_thread(store):
    client = FakeClient()
    asked = []

    def answer(question, thread_id, user_id):
        asked.append((question, thread_id, user_id))
        return reply()

    handle(MENTION, client, answer)
    assert asked == [("How many users signed up in 2024?", "C1:100.1", "U42")]
    assert client.calls == [
        ("post", {"channel": "C1", "thread_ts": "100.1", "text": slack_app.WORKING_TEXT}),
        ("update", {"channel": "C1", "ts": "working.ts", "text": "7,420"}),
    ]


def test_a_quick_answer_goes_out_as_one_message():
    client = FakeClient()
    handle(MENTION, client, lambda q, t, u: reply("Hi!", route="ask"), working_delay=5)
    assert client.calls == [("post", {"channel": "C1", "thread_ts": "100.1", "text": "Hi!"})]


def test_a_slow_answer_gets_working_on_it_first_then_the_answer_in_its_place():
    client = FakeClient()

    def slow(q, t, u):
        time.sleep(0.4)
        return reply()

    handle(MENTION, client, slow, working_delay=0.05)
    assert client.calls == [
        ("post", {"channel": "C1", "thread_ts": "100.1", "text": slack_app.WORKING_TEXT}),
        ("update", {"channel": "C1", "ts": "working.ts", "text": "7,420"}),
    ]


def test_a_direct_message_is_answered_in_its_thread():
    client = FakeClient()
    event = {"type": "message", "channel_type": "im", "text": "hi", "user": "U42", "channel": "D1", "ts": "5.5"}
    handle(event, client, lambda q, t, u: reply("hello"))
    assert client.calls[0][1]["thread_ts"] == "5.5"
    assert client.calls[-1] == ("update", {"channel": "D1", "ts": "working.ts", "text": "hello"})


@pytest.mark.parametrize("event_type", ["app_mention", "message"])
def test_events_with_a_bot_id_are_ignored(event_type):
    client = FakeClient()
    event = {**MENTION, "type": event_type, "channel_type": "im", "bot_id": "B1"}

    def answer(*args):
        raise AssertionError("answered a bot")

    handle(event, client, answer)
    assert client.calls == []


def test_the_sixth_question_in_a_minute_is_held_back():
    client = FakeClient()
    limiter = RateLimiter(limit=5, window=60.0)
    asked = []

    def answer(q, t, u):
        asked.append(q)
        return reply()

    for _ in range(6):
        handle(MENTION, client, answer, limiter=limiter)
    assert len(asked) == 5
    kind, message = client.calls[-1]
    assert kind == "post" and message["thread_ts"] == "100.1"
    assert "5 questions in the last minute" in message["text"]


def test_an_answer_carries_its_thread_state_as_message_metadata(store):
    client = FakeClient()

    def answer(q, thread_id, u):
        store.set(thread_id, STATE)
        return reply()

    handle(MENTION, client, answer)
    assert client.calls[-1] == (
        "update",
        {"channel": "C1", "ts": "working.ts", "text": "7,420", "metadata": STATE.to_metadata()},
    )


@pytest.mark.parametrize("route", ["ask", "refuse", "error"])
def test_only_answers_carry_metadata(store, route):
    store.set("C1:100.1", STATE)
    client = FakeClient()
    handle(MENTION, client, lambda q, t, u: reply("no", route=route))
    assert "metadata" not in client.calls[-1][1]


def test_after_a_restart_a_follow_up_rebuilds_state_from_the_bots_own_replies(store):
    client = FakeClient(
        replies=[
            {"user": "U42", "text": "How many users signed up in 2024?", "ts": "100.1"},
            {"user": "U_R2V2", "bot_id": "B_R2V2", "text": "*6,014*", "metadata": STATE.to_metadata(), "ts": "100.2"},
        ]
    )
    seen = []

    def answer(q, thread_id, u):
        seen.append(thread_state.STORE.get(thread_id))
        return reply()

    handle(FOLLOW_UP, client, answer, identity=IDENTITY)
    assert seen == [STATE]
    assert client.calls[0] == ("replies", {"channel": "C1", "ts": "100.1", "include_all_metadata": True, "limit": 200})


def test_no_rebuild_outside_threads_or_when_the_state_is_known(store):
    client = FakeClient()
    handle(MENTION, client, lambda q, t, u: reply(), identity=IDENTITY)
    store.set("C1:100.1", STATE)
    handle(FOLLOW_UP, client, lambda q, t, u: reply(), identity=IDENTITY)
    assert [kind for kind, _ in client.calls if kind == "replies"] == []


def test_a_failed_rebuild_still_answers(store):
    client = FakeClient(replies_error=SlackApiError("missing_scope", {"error": "missing_scope"}))
    handle(FOLLOW_UP, client, lambda q, t, u: reply("answered"), identity=IDENTITY)
    assert client.calls[-1][1]["text"] == "answered"


def test_a_chart_is_uploaded_into_the_thread():
    client = FakeClient()
    handle(MENTION, client, lambda q, t, u: reply("Here's the chart.", chart_path="/tmp/c.png"))
    assert client.calls[-1] == (
        "upload",
        {"channel": "C1", "thread_ts": "100.1", "file": "/tmp/c.png", "title": "Chart"},
    )


def test_a_failed_chart_upload_says_so_in_the_thread():
    client = FakeClient(upload_error=SlackApiError("missing_scope", {"error": "missing_scope"}))
    handle(MENTION, client, lambda q, t, u: reply("Here's the chart.", chart_path="/tmp/c.png"))
    assert client.calls[-1] == (
        "post",
        {"channel": "C1", "thread_ts": "100.1", "text": slack_app.CHART_FAILED_TEXT},
    )


def test_an_unexpected_failure_still_replies():
    client = FakeClient()

    def answer(*args):
        raise ValueError("boom")

    handle(MENTION, client, answer)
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


class FakeWebClient:
    def auth_test(self):
        return {"user_id": "U_R2V2", "bot_id": "B_R2V2", "user": "r2v2", "team": "Beam"}


class FakeApp:
    instances: ClassVar[list] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.handlers = {}
        self.client = FakeWebClient()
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
    events: ClassVar[list] = []

    def __init__(self, app, app_token):
        self.app, self.app_token = app, app_token
        self.client = FakeSocketClient()
        self.started = False
        FakeHandler.instances.append(self)

    def start(self):
        FakeHandler.events.append("start")
        self.started = True


@pytest.fixture
def package_logger(monkeypatch):
    """The bot's "slackbot" logger, restored after the test."""
    log = logging.getLogger("slackbot")
    monkeypatch.setattr(log, "handlers", [])
    monkeypatch.setattr(log, "level", logging.NOTSET)
    monkeypatch.setattr(log, "propagate", True)
    return log


@pytest.fixture
def fake_slack(monkeypatch):
    monkeypatch.setattr(slack_app, "load_dotenv", lambda: None)
    monkeypatch.setattr(slack_app, "App", FakeApp)
    monkeypatch.setattr(slack_app, "SocketModeHandler", FakeHandler)
    monkeypatch.setattr(bot, "warm_up", lambda: FakeHandler.events.append("warm_up") or 0.0)


def test_run_warms_up_then_connects_as_r2v2_with_the_v2_tokens_only(monkeypatch, package_logger, fake_slack, store):
    for name, value in {
        "V2_SLACK_BOT_TOKEN": "xoxb-v2",
        "V2_SLACK_APP_TOKEN": "xapp-v2",
        "SLACK_BOT_TOKEN": "xoxb-v1",
        "SLACK_APP_TOKEN": "xapp-v1",
        "SLACK_SIGNING_SECRET": "v1-secret",
    }.items():
        monkeypatch.setenv(name, value)
    FakeHandler.events.clear()

    slack_app.run()

    app, handler = FakeApp.instances[-1], FakeHandler.instances[-1]
    assert FakeHandler.events == ["warm_up", "start"]
    assert app.kwargs["token"] == "xoxb-v2"
    assert app.kwargs["signing_secret"] == ""
    assert handler.app is app and handler.app_token == "xapp-v2"
    assert set(app.handlers) == {"app_mention", "message"}
    assert len(handler.client.message_listeners) == 1

    asked = []
    monkeypatch.setattr(bot, "answer", lambda q, t=None, u=None: asked.append(q) or reply(f"answered: {q}"))
    client = FakeClient(replies=[{"user": "U_R2V2", "bot_id": "B_R2V2", "metadata": STATE.to_metadata()}])
    app.handlers["app_mention"](event=FOLLOW_UP, client=client)
    assert asked == ["And in 2025?"]
    assert thread_state.STORE.get("C1:100.1") == STATE


def test_run_logs_to_the_console_without_taking_over_the_root_logger(monkeypatch, package_logger, fake_slack):
    monkeypatch.setenv("V2_SLACK_BOT_TOKEN", "xoxb-v2")
    monkeypatch.setenv("V2_SLACK_APP_TOKEN", "xapp-v2")
    root_handlers = list(logging.getLogger().handlers)

    slack_app.run()
    slack_app.run()

    assert logging.getLogger().handlers == root_handlers
    assert len(package_logger.handlers) == 1
    assert package_logger.level == logging.INFO
    assert package_logger.propagate is False
