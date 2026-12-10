"""Message Parser: turn a Slack event into a clean question with its thread and user."""

import re
from dataclasses import dataclass

MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]*)?>")


@dataclass(frozen=True)
class SlackMessage:
    """What the bot keeps from a Slack message.

    Attributes
    ----------
    text : str
        The question, with @mentions stripped.
    channel : str
        The channel or DM the message came from.
    thread_ts : str
        The thread to reply in: the message's thread, or the message itself.
    thread_id : str
        ``channel:thread_ts``, unique across channels; the key for thread state.
    user_id : str or None
        Who asked.
    """

    text: str
    channel: str
    thread_ts: str
    thread_id: str
    user_id: str | None


def clean_question(text: str) -> str:
    """Strip Slack @mentions and extra whitespace from a message.

    Parameters
    ----------
    text : str
        Raw Slack message text.

    Returns
    -------
    str
        The question as the user typed it, without mentions.
    """
    return " ".join(MENTION.sub(" ", text or "").split())


def parse_event(event: dict) -> SlackMessage | None:
    """Read an ``app_mention`` or ``message`` event.

    Parameters
    ----------
    event : dict
        The event payload from Slack.

    Returns
    -------
    SlackMessage or None
        None for events the bot must ignore: anything from a bot, edits and
        other subtypes, and channel messages that don't mention the bot
        (those arrive separately as ``app_mention``).
    """
    if event.get("bot_id") or event.get("subtype"):
        return None
    if event.get("type") == "message" and event.get("channel_type") != "im":
        return None
    channel = event["channel"]
    thread_ts = event.get("thread_ts") or event["ts"]
    return SlackMessage(
        text=clean_question(event.get("text", "")),
        channel=channel,
        thread_ts=thread_ts,
        thread_id=f"{channel}:{thread_ts}",
        user_id=event.get("user"),
    )
