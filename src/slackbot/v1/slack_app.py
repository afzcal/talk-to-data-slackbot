"""v1's Slack app, ``analyst-agent-arturo``, in Socket Mode.

Answers @mentions in channels and direct messages, in the message's thread, and replies
without a mention in channel threads it has already answered in. "Working on it..."
appears only when an answer takes more than a second, and goes away when it arrives.
Reads only ``SLACK_BOT_TOKEN`` and ``SLACK_APP_TOKEN``, and only inside ``run()``.
"""

import logging
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk.errors import SlackApiError

from slackbot.v1 import bot
from slackbot.v1.intake.parser import SlackMessage, parse_event

logger = logging.getLogger(__name__)

WORKING_TEXT = "Working on it..."
WORKING_DELAY = 1.0
UPLOAD_FAILED_NOTE = "(I made a chart but couldn't upload it to Slack.)"
APOLOGY_TEXT = "Sorry, something went wrong while I was answering. Please try again."


class AnsweredThreads:
    """The channel threads the bot has replied in, so replies there need no mention."""

    def __init__(self, max_threads: int = 5000):
        self._threads: OrderedDict[str, None] = OrderedDict()
        self._max = max_threads
        self._lock = threading.Lock()

    def add(self, thread_id: str) -> None:
        with self._lock:
            self._threads.pop(thread_id, None)
            self._threads[thread_id] = None
            while len(self._threads) > self._max:
                self._threads.popitem(last=False)

    def __contains__(self, thread_id: str) -> bool:
        with self._lock:
            return thread_id in self._threads


_answered = AnsweredThreads()


class WorkingNote:
    """Posts "Working on it..." if the answer isn't ready after ``WORKING_DELAY`` seconds; removes it after."""

    def __init__(self, client, channel: str, thread_ts: str):
        self._client, self._channel, self._thread_ts = client, channel, thread_ts
        self._lock = threading.Lock()
        self._done = False
        self._ts = None
        self._timer = threading.Timer(WORKING_DELAY, self._post)
        self._timer.daemon = True

    def start(self) -> "WorkingNote":
        self._timer.start()
        return self

    def _post(self) -> None:
        with self._lock:
            if self._done:
                return
            try:
                response = self._client.chat_postMessage(channel=self._channel, thread_ts=self._thread_ts, text=WORKING_TEXT)
                self._ts = response["ts"]
            except SlackApiError as exc:
                logger.warning("Couldn't post the working note: %s", exc.response.get("error"))

    def finish(self) -> None:
        """Stop the timer, and delete the note if it was posted."""
        self._timer.cancel()
        with self._lock:
            self._done = True
            ts = self._ts
        if ts:
            try:
                self._client.chat_delete(channel=self._channel, ts=ts)
            except SlackApiError as exc:
                logger.warning("Couldn't remove the working note: %s", exc.response.get("error"))


def post_reply(client, message: SlackMessage, reply: dict) -> None:
    """Post a ``BotReply`` in the message's thread, uploading the chart if there is one.

    Parameters
    ----------
    client : slack_sdk.WebClient
    message : SlackMessage
    reply : BotReply
    """
    text = reply["text"]
    chart_path = reply.get("chart_path")
    if chart_path:
        try:
            client.files_upload_v2(
                channel=message.channel,
                thread_ts=message.thread_ts,
                file=chart_path,
                filename=Path(chart_path).name,
                initial_comment=text,
            )
            return
        except SlackApiError as exc:
            logger.warning("Chart upload failed: %s", exc.response.get("error"))
            text = f"{text}\n{UPLOAD_FAILED_NOTE}"
    client.chat_postMessage(channel=message.channel, thread_ts=message.thread_ts, text=text)


def _apologize(client, message: SlackMessage) -> None:
    try:
        client.chat_postMessage(channel=message.channel, thread_ts=message.thread_ts, text=APOLOGY_TEXT)
    except SlackApiError as exc:
        logger.warning("Couldn't post the apology either: %s", exc.response.get("error"))


def handle_event(event: dict, client) -> None:
    """Answer one Slack event in its thread; ignore bots, edits, and empty messages.

    If answering or posting the answer fails, an apology goes in the thread instead.

    Parameters
    ----------
    event : dict
        An ``app_mention`` or direct ``message`` event.
    client : slack_sdk.WebClient
    """
    message = parse_event(event)
    if message is None:
        return
    started = time.perf_counter()
    note = WorkingNote(client, message.channel, message.thread_ts).start()
    try:
        reply = bot.answer(message.question, thread_id=message.thread_id, user_id=message.user_id)
        post_reply(client, message, reply)
    except Exception as exc:  # noqa: BLE001 - the person always gets a reply, never just a vanished note
        error = exc.response.get("error") if isinstance(exc, SlackApiError) else type(exc).__name__
        logger.warning("Replying failed with %s; posting an apology instead", error)
        _apologize(client, message)
    finally:
        note.finish()
    _answered.add(message.thread_id)
    logger.info("Replied in %.2fs, including Slack's posts.", time.perf_counter() - started)


def is_follow_up_in_answered_thread(event: dict, bot_user_id: str | None) -> bool:
    """A channel reply, without a mention of the bot, in a thread the bot has answered in."""
    thread_ts = event.get("thread_ts")
    if event.get("channel_type") not in ("channel", "group") or not thread_ts or thread_ts == event.get("ts"):
        return False
    text = event.get("text") or ""
    mentions_bot = f"<@{bot_user_id}" in text if bot_user_id else "<@" in text
    return not mentions_bot and f"{event.get('channel')}:{thread_ts}" in _answered


def register(app) -> None:
    """Add the two listeners: @mentions in channels, and messages (DMs and thread follow-ups).

    A channel message that mentions the bot also arrives as ``app_mention``, so the
    message listener skips it rather than answer twice.

    Parameters
    ----------
    app : slack_bolt.App
    """

    @app.event("app_mention")
    def on_mention(event, client, context=None):
        if event.get("channel", "").startswith("D"):
            return  # a DM arrives as a message event too; answer it once
        handle_event(event, client)

    @app.event("message")
    def on_message(event, client, context=None):
        bot_user_id = (context or {}).get("bot_user_id")
        if event.get("channel_type") == "im" or is_follow_up_in_answered_thread(event, bot_user_id):
            handle_event(event, client)


def on_hello(client, message: dict, raw_message: str) -> None:
    """Log how many connections Slack reports for this app, and warn above 1.

    Slack gives each event to only one open connection, so a second process running the
    same app takes some of the messages.
    """
    if message.get("type") != "hello":
        return
    count = message.get("num_connections")
    logger.info("Connected. Slack reports %s open connection(s) for this app.", count)
    if count and count > 1:
        logger.warning("Another process is connected to this app and will get some of its messages.")


def create_app(bot_token: str, verify_token: bool = True) -> App:
    """Build the Bolt app with its listeners; Socket Mode needs no signing secret.

    Parameters
    ----------
    bot_token : str
    verify_token : bool
        Call Slack's ``auth.test`` on the token (off only in tests).

    Returns
    -------
    slack_bolt.App
    """
    app = App(
        token=bot_token,
        signing_secret="",
        request_verification_enabled=False,
        token_verification_enabled=verify_token,
    )
    register(app)
    return app


def run() -> None:
    """Warm up, then connect to Slack in Socket Mode and answer until stopped (Ctrl+C).

    The warm-up (Postgres patch, PandasAI and its datasets, the database connection, and
    a first LLM call) happens before connecting, so the first question is as fast as the rest.
    """
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    started = time.perf_counter()
    bot.warm_up()
    logger.info("Warmed up in %.1fs; connecting to Slack.", time.perf_counter() - started)
    app = create_app(os.environ["SLACK_BOT_TOKEN"])
    handler = SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"])
    handler.client.message_listeners.append(on_hello)
    handler.start()
