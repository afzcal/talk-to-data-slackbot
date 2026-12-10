import logging
import threading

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

ANSWER = {"text": "6,014 users signed up in 2024.", "route": "answer", "sql": "SELECT 1", "chart_path": None}


class FakeSlackClient:
    """Records what the app would send to Slack."""

    def __init__(self, upload_error: str | None = None):
        self.posts: list[dict] = []
        self.uploads: list[dict] = []
        self.deleted: list[str] = []
        self.upload_error = upload_error
        self.posted = threading.Event()

    def chat_postMessage(self, **kwargs):
        self.posts.append(kwargs)
        self.posted.set()
        return {"ts": f"9.{len(self.posts)}"}

    def chat_delete(self, channel, ts):
        self.deleted.append(ts)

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


@pytest.fixture(autouse=True)
def fresh_threads(monkeypatch):
    monkeypatch.setattr(slack_app, "_answered", slack_app.AnsweredThreads())


@pytest.fixture
def answers(monkeypatch):
    calls = []

    def fake_answer(question, thread_id=None, user_id=None):
        calls.append((question, thread_id, user_id))
        return ANSWER

    monkeypatch.setattr(bot, "answer", fake_answer)
    return calls


MENTION = {"type": "app_mention", "text": "<@UBOT> How many users signed up in 2024?", "user": "U1", "channel": "C1", "ts": "10.1"}
CONTEXT = {"bot_user_id": "UBOT"}


def reply_in_thread(text="And in 2025?", thread_ts="10.1", **extra):
    return {"type": "message", "channel_type": "channel", "text": text, "user": "U1", "channel": "C1",
            "ts": "11.1", "thread_ts": thread_ts, **extra}


def test_a_fast_answer_goes_straight_into_the_thread_with_no_working_note(answers):
    client = FakeSlackClient()
    handle_event(MENTION, client)
    assert answers == [("How many users signed up in 2024?", "C1:10.1", "U1")]
    assert client.posts == [{"channel": "C1", "thread_ts": "10.1", "text": ANSWER["text"]}]
    assert client.deleted == []


def test_a_slow_answer_shows_a_working_note_and_removes_it_after(monkeypatch):
    monkeypatch.setattr(slack_app, "WORKING_DELAY", 0.01)
    client = FakeSlackClient()

    def slow_answer(question, thread_id=None, user_id=None):
        assert client.posted.wait(2), "the working note never appeared"
        return ANSWER

    monkeypatch.setattr(bot, "answer", slow_answer)
    handle_event(MENTION, client)
    assert [p["text"] for p in client.posts] == [WORKING_TEXT, ANSWER["text"]]
    assert client.deleted == ["9.1"]


def test_events_with_bot_id_are_ignored(answers):
    client = FakeSlackClient()
    handle_event({**MENTION, "bot_id": "B1"}, client)
    assert answers == []
    assert client.posts == []


def test_chart_and_its_numbers_go_up_together(monkeypatch, tmp_path):
    chart = tmp_path / "c.png"
    chart.write_bytes(b"png")
    monkeypatch.setattr(bot, "answer", lambda q, thread_id=None, user_id=None: {**ANSWER, "chart_path": str(chart)})
    client = FakeSlackClient()
    handle_event(MENTION, client)
    assert client.posts == []
    assert client.uploads == [
        {"channel": "C1", "thread_ts": "10.1", "file": str(chart), "filename": "c.png", "initial_comment": ANSWER["text"]}
    ]


def test_failed_chart_upload_falls_back_to_text(monkeypatch, tmp_path):
    chart = tmp_path / "c.png"
    chart.write_bytes(b"png")
    monkeypatch.setattr(bot, "answer", lambda q, thread_id=None, user_id=None: {**ANSWER, "chart_path": str(chart)})
    client = FakeSlackClient(upload_error="missing_scope")
    handle_event(MENTION, client)
    assert client.posts[-1]["text"].startswith(ANSWER["text"])
    assert "couldn't upload" in client.posts[-1]["text"]


def test_register_answers_dms_and_channel_mentions(answers):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["app_mention"](event={**MENTION, "channel": "D1"}, client=client, context=CONTEXT)
    assert answers == []
    app.listeners["message"](event={"text": "Revenue in March 2026?", "user": "U1", "channel": "D1", "ts": "2.0",
                                    "channel_type": "im"}, client=client, context=CONTEXT)
    app.listeners["app_mention"](event=MENTION, client=client, context=CONTEXT)
    assert [c[1] for c in answers] == ["D1:2.0", "C1:10.1"]


def test_dm_from_the_bot_itself_is_ignored(answers):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["message"](event={"text": "8,123", "bot_id": "B1", "channel": "D1", "ts": "3.0", "channel_type": "im"},
                             client=client, context=CONTEXT)
    assert answers == []
    assert client.posts == []


def test_a_reply_without_a_mention_in_a_thread_the_bot_answered_is_answered(answers):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["app_mention"](event=MENTION, client=client, context=CONTEXT)
    app.listeners["message"](event=reply_in_thread(), client=client, context=CONTEXT)
    assert [c[:2] for c in answers] == [("How many users signed up in 2024?", "C1:10.1"), ("And in 2025?", "C1:10.1")]
    assert client.posts[-1]["thread_ts"] == "10.1"


@pytest.mark.parametrize(
    "event",
    [
        reply_in_thread(thread_ts="55.5"),
        reply_in_thread(thread_ts=None),
        {**reply_in_thread(), "thread_ts": "11.1"},
        reply_in_thread(text="<@UBOT> And in 2025?"),
        reply_in_thread(bot_id="B2"),
    ],
    ids=["thread-the-bot-never-answered", "top-level-message", "thread-parent", "mentions-the-bot", "from-a-bot"],
)
def test_other_channel_messages_are_ignored(answers, event):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["app_mention"](event=MENTION, client=client, context=CONTEXT)
    app.listeners["message"](event=event, client=client, context=CONTEXT)
    assert len(answers) == 1


def test_a_thread_reply_also_sent_to_the_channel_is_answered(answers):
    app = FakeApp()
    register(app)
    client = FakeSlackClient()
    app.listeners["app_mention"](event=MENTION, client=client, context=CONTEXT)
    app.listeners["message"](event=reply_in_thread(subtype="thread_broadcast"), client=client, context=CONTEXT)
    assert len(answers) == 2


def test_answered_threads_are_capped():
    threads = slack_app.AnsweredThreads(max_threads=2)
    for key in ("a", "b", "c"):
        threads.add(key)
    assert "a" not in threads and "c" in threads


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


class FailingPostClient(FakeSlackClient):
    """Fails to post the first message (the answer), like Slack's msg_too_long; or every message."""

    def __init__(self, failures: int = 1):
        super().__init__()
        self.failures = failures

    def chat_postMessage(self, **kwargs):
        if self.failures:
            self.failures -= 1
            raise SlackApiError("post failed", {"ok": False, "error": "msg_too_long"})
        return super().chat_postMessage(**kwargs)


def test_a_crash_while_answering_still_posts_an_apology_in_the_thread(monkeypatch):
    def crash(question, thread_id=None, user_id=None):
        raise ValueError("Axis limits cannot be NaN or Inf")

    monkeypatch.setattr(bot, "answer", crash)
    client = FakeSlackClient()
    handle_event(MENTION, client)
    assert client.posts == [{"channel": "C1", "thread_ts": "10.1", "text": slack_app.APOLOGY_TEXT}]


def test_a_failed_post_of_the_answer_is_followed_by_an_apology(answers):
    client = FailingPostClient()
    handle_event(MENTION, client)
    assert client.posts == [{"channel": "C1", "thread_ts": "10.1", "text": slack_app.APOLOGY_TEXT}]


def test_when_slack_refuses_every_post_the_handler_still_returns(answers, caplog):
    client = FailingPostClient(failures=2)
    with caplog.at_level(logging.WARNING, logger=slack_app.logger.name):
        handle_event(MENTION, client)
    assert client.posts == []
    assert "msg_too_long" in caplog.text
