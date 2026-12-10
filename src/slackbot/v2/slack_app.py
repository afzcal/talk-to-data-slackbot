"""R2V2's Slack app: Socket Mode, @mentions in channels and direct messages.

Start it with ``poetry run slackbot v2`` from the repo root. Nothing here
connects to Slack until ``run()`` is called, and ``run()`` warms the bot up
before it connects, so the first question is as quick as the rest.
"""

import logging
import math
import os
import threading
from collections.abc import Callable

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from slackbot.contract import BotReply
from slackbot.v2 import bot
from slackbot.v2.intake import rate_limit
from slackbot.v2.intake.parser import SlackMessage, parse_event
from slackbot.v2.intake.rate_limit import RateLimiter
from slackbot.v2.orchestration import thread_state
from slackbot.v2.orchestration.thread_state import ThreadStateStore, latest_from_replies

logger = logging.getLogger(__name__)

WORKING_TEXT = "Working on it..."
WORKING_DELAY = 1.0
FAILED_TEXT = "Sorry, something went wrong on my side. Please try again in a minute."
CHART_FAILED_TEXT = "I made a chart but couldn't upload it here."

Answer = Callable[[str, str | None, str | None], BotReply]


class _ThreadReply:
    """The bot's one reply in a thread: "Working on it..." if the answer is slow, then the answer.

    With ``delay`` None the working message goes out at once; otherwise a
    timer posts it after ``delay`` seconds unless the answer is ready first,
    so quick replies arrive as a single message and slow ones never wait on
    the extra Slack call.
    """

    def __init__(self, client, channel: str, thread_ts: str, delay: float | None):
        self._client, self._channel, self._thread_ts = client, channel, thread_ts
        self._lock = threading.Lock()
        self._ts = None
        self._sent = False
        self._timer = None
        if delay is None:
            self._post_working()
        else:
            self._timer = threading.Timer(delay, self._post_working)
            self._timer.daemon = True
            self._timer.start()

    def _post_working(self) -> None:
        with self._lock:
            if not self._sent:
                self._ts = self._client.chat_postMessage(
                    channel=self._channel, thread_ts=self._thread_ts, text=WORKING_TEXT
                )["ts"]

    def send(self, text: str, metadata: dict | None = None) -> None:
        """Post the answer, in place of the working message if there is one."""
        if self._timer is not None:
            self._timer.cancel()
        extra = {"metadata": metadata} if metadata else {}
        with self._lock:
            self._sent = True
            if self._ts:
                self._client.chat_update(channel=self._channel, ts=self._ts, text=text, **extra)
            else:
                self._client.chat_postMessage(channel=self._channel, thread_ts=self._thread_ts, text=text, **extra)


def _rebuild_state(client, msg: SlackMessage, identity: dict, store: ThreadStateStore) -> None:
    """After a restart, read the thread's state back from the bot's own replies."""
    try:
        replies = client.conversations_replies(
            channel=msg.channel, ts=msg.thread_ts, include_all_metadata=True, limit=200
        )
    except Exception as exc:  # noqa: BLE001 - without history access the bot answers without state
        logger.warning("Couldn't read the thread to rebuild its state: %s", type(exc).__name__)
        return
    state = latest_from_replies(replies.get("messages", []), identity.get("user_id"), identity.get("bot_id"))
    if state is not None:
        store.set(msg.thread_id, state)
        logger.info("Rebuilt thread state from the bot's replies: %s, %s", state.metric, state.period)


def handle_event(
    event: dict,
    client,
    answer: Answer,
    *,
    limiter: RateLimiter | None = None,
    store: ThreadStateStore | None = None,
    identity: dict | None = None,
    working_delay: float | None = WORKING_DELAY,
) -> None:
    """Answer one Slack event in its thread.

    Parameters
    ----------
    event : dict
        An ``app_mention`` or ``message`` event.
    client : slack_sdk.WebClient
        Posts and updates messages (a fake in tests).
    answer : callable
        ``bot.answer`` in production.
    limiter : RateLimiter, optional
        The per-user limit; the shared one by default.
    store : ThreadStateStore, optional
        Thread states; the shared one by default.
    identity : dict, optional
        This bot's ``user_id`` and ``bot_id``, to find its own replies.
    working_delay : float or None
        Seconds before "Working on it..." goes out; None posts it at once.
    """
    msg = parse_event(event)
    if msg is None:
        return
    limiter = limiter or rate_limit.LIMITER
    store = store or thread_state.STORE
    wait = limiter.check(msg.user_id)
    if wait:
        logger.info("Rate limit: held back a question for %.0fs", wait)
        text = rate_limit.LIMIT_TEXT.format(limit=limiter.limit, seconds=math.ceil(wait))
        client.chat_postMessage(channel=msg.channel, thread_ts=msg.thread_ts, text=text)
        return
    if event.get("thread_ts") and identity and store.get(msg.thread_id) is None:
        _rebuild_state(client, msg, identity, store)

    slot = _ThreadReply(client, msg.channel, msg.thread_ts, working_delay)
    reply = None
    try:
        reply = answer(msg.text, msg.thread_id, msg.user_id)
        text = reply["text"]
    except Exception as exc:  # noqa: BLE001 - the asker must always get a reply
        logger.error("answer() failed: %s", type(exc).__name__)
        text = FAILED_TEXT
    state = store.get(msg.thread_id) if reply and reply["route"] == "answer" else None
    slot.send(text, metadata=state.to_metadata() if state else None)
    if reply and reply["chart_path"]:
        try:
            client.files_upload_v2(
                channel=msg.channel, thread_ts=msg.thread_ts, file=reply["chart_path"], title="Chart"
            )
        except Exception as exc:  # noqa: BLE001 - a missing scope or file shouldn't go silent
            logger.error("Chart upload failed: %s", type(exc).__name__)
            client.chat_postMessage(channel=msg.channel, thread_ts=msg.thread_ts, text=CHART_FAILED_TEXT)


def on_hello(message: dict) -> None:
    """Log how many connections Slack reports for the app; warn above one.

    Slack gives each event to one open connection, so a second process
    connected as R2V2 would take some of the messages.
    """
    if message.get("type") != "hello":
        return
    count = message.get("num_connections")
    logger.info("Connected as R2V2. Slack reports %s open connection(s).", count)
    if count and count > 1:
        logger.warning("Another process is connected as R2V2 and will get some of the messages.")


def _log_to_console() -> None:
    # Only the bot's own logger: PandasAI sets up the root logger to write
    # its prompts and code to pandasai.log, and that should stay there.
    package_logger = logging.getLogger("slackbot")
    if not package_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        package_logger.addHandler(handler)
    package_logger.setLevel(logging.INFO)
    package_logger.propagate = False


def run() -> None:
    """Warm up, then connect R2V2 in Socket Mode and answer until stopped (Ctrl+C)."""
    load_dotenv()
    _log_to_console()
    bot.warm_up()
    app = App(
        token=os.environ["V2_SLACK_BOT_TOKEN"],
        signing_secret="",
        request_verification_enabled=False,
    )
    auth = app.client.auth_test()
    identity = {"user_id": auth.get("user_id"), "bot_id": auth.get("bot_id")}

    @app.event("app_mention")
    def on_mention(event, client):
        handle_event(event, client, bot.answer, identity=identity)

    @app.event("message")
    def on_message(event, client):
        handle_event(event, client, bot.answer, identity=identity)

    handler = SocketModeHandler(app, os.environ["V2_SLACK_APP_TOKEN"])
    handler.client.message_listeners.append(lambda _client, message, _raw: on_hello(message))
    handler.start()
