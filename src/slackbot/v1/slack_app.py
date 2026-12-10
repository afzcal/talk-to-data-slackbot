"""v1's Slack app, ``analyst-agent-arturo``, in Socket Mode.

Answers @mentions in channels and direct messages, in the message's thread. Reads only
``SLACK_BOT_TOKEN`` and ``SLACK_APP_TOKEN``, and only inside ``run()``.
"""

import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk.errors import SlackApiError

from slackbot.v1 import bot
from slackbot.v1.intake.parser import SlackMessage, parse_event

logger = logging.getLogger(__name__)

WORKING_TEXT = "Working on it..."
UPLOAD_FAILED_NOTE = "(I made a chart but couldn't upload it to Slack.)"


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


def handle_event(event: dict, client) -> None:
    """Answer one Slack event in its thread; ignore bots, edits, and empty messages.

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
    client.chat_postMessage(channel=message.channel, thread_ts=message.thread_ts, text=WORKING_TEXT)
    reply = bot.answer(message.question, thread_id=message.thread_id, user_id=message.user_id)
    post_reply(client, message, reply)
    logger.info("Replied in %.2fs, including Slack's posts.", time.perf_counter() - started)


def register(app) -> None:
    """Add the two listeners: @mentions in channels, and direct messages.

    Parameters
    ----------
    app : slack_bolt.App
    """

    @app.event("app_mention")
    def on_mention(event, client):
        if event.get("channel", "").startswith("D"):
            return  # a DM arrives as a message event too; answer it once
        handle_event(event, client)

    @app.event("message")
    def on_message(event, client):
        if event.get("channel_type") != "im":
            return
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
