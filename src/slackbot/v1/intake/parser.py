"""Message Parser: turn a Slack event into the question, its thread, and its user."""

import re
from dataclasses import dataclass

MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]*)?>")


@dataclass(frozen=True)
class SlackMessage:
    """What the bot keeps from a Slack message.

    Attributes
    ----------
    question : str
        The text with mentions removed.
    channel : str
        The Slack channel or DM id.
    thread_ts : str
        The thread to reply in: the parent's ts, or the message's own ts if it starts a thread.
    thread_id : str
        A key for the thread that is unique across channels, ``"<channel>:<thread_ts>"``.
    user_id : str | None
        The Slack user who asked.
    """

    question: str
    channel: str
    thread_ts: str
    thread_id: str
    user_id: str | None


def clean_question(text: str) -> str:
    """Remove @mentions, undo Slack's HTML escaping, and trim whitespace.

    Parameters
    ----------
    text : str
        Raw message text.

    Returns
    -------
    str
        The question as the user typed it.
    """
    text = MENTION.sub(" ", text)
    text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return " ".join(text.split())


def parse_event(event: dict) -> SlackMessage | None:
    """Parse an ``app_mention`` or ``message`` event.

    Parameters
    ----------
    event : dict
        The Slack event payload.

    Returns
    -------
    SlackMessage | None
        None for events the bot must ignore: anything from a bot (``bot_id``), message
        subtypes such as edits and deletions (a thread reply also sent to the channel
        is kept), and messages with no text left after the mention is removed.
    """
    if event.get("bot_id") or event.get("subtype") not in (None, "thread_broadcast"):
        return None
    question = clean_question(event.get("text") or "")
    if not question:
        return None
    channel = event["channel"]
    thread_ts = event.get("thread_ts") or event["ts"]
    return SlackMessage(
        question=question,
        channel=channel,
        thread_ts=thread_ts,
        thread_id=f"{channel}:{thread_ts}",
        user_id=event.get("user"),
    )
