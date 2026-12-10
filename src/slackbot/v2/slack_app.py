"""R2V2's Slack app: Socket Mode, @mentions in channels and direct messages.

Start it with ``poetry run slackbot v2`` from the repo root. Nothing here
connects to Slack until ``run()`` is called.
"""

import logging
import os
from collections.abc import Callable

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from slackbot.contract import BotReply
from slackbot.v2 import bot
from slackbot.v2.intake.parser import parse_event

logger = logging.getLogger(__name__)

WORKING_TEXT = "Working on it..."
FAILED_TEXT = "Sorry, something went wrong on my side. Please try again in a minute."
CHART_FAILED_TEXT = "I made a chart but couldn't upload it here."

Answer = Callable[[str, str | None, str | None], BotReply]


def handle_event(event: dict, client, answer: Answer) -> None:
    """Answer one Slack event in its thread.

    Parameters
    ----------
    event : dict
        An ``app_mention`` or ``message`` event.
    client : slack_sdk.WebClient
        Posts and updates messages (a fake in tests).
    answer : callable
        ``bot.answer`` in production.
    """
    msg = parse_event(event)
    if msg is None:
        return
    working = client.chat_postMessage(channel=msg.channel, thread_ts=msg.thread_ts, text=WORKING_TEXT)
    reply = None
    try:
        reply = answer(msg.text, msg.thread_id, msg.user_id)
        text = reply["text"]
    except Exception as exc:  # noqa: BLE001 - the asker must always get a reply
        logger.error("answer() failed: %s", type(exc).__name__)
        text = FAILED_TEXT
    client.chat_update(channel=msg.channel, ts=working["ts"], text=text)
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
    """Connect R2V2 in Socket Mode and answer until stopped (Ctrl+C)."""
    load_dotenv()
    _log_to_console()
    app = App(
        token=os.environ["V2_SLACK_BOT_TOKEN"],
        signing_secret="",
        request_verification_enabled=False,
    )

    @app.event("app_mention")
    def on_mention(event, client):
        handle_event(event, client, bot.answer)

    @app.event("message")
    def on_message(event, client):
        handle_event(event, client, bot.answer)

    handler = SocketModeHandler(app, os.environ["V2_SLACK_APP_TOKEN"])
    handler.client.message_listeners.append(lambda _client, message, _raw: on_hello(message))
    handler.start()
