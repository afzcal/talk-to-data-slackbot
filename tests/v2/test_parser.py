import pytest

from slackbot.v2.intake.parser import clean_question, parse_event


def test_clean_question_strips_mention_and_spaces():
    assert clean_question("<@U0BOT>  How many users signed up in 2024? ") == (
        "How many users signed up in 2024?"
    )


def test_clean_question_strips_every_mention():
    assert clean_question("hey <@U0BOT> what about <@U123|ana>?") == "hey what about ?"


def test_mention_in_channel_starts_a_thread_on_its_own_ts():
    event = {
        "type": "app_mention",
        "text": "<@U0BOT> What was our total revenue in March 2026?",
        "user": "U42",
        "channel": "C1",
        "ts": "1700000000.000100",
    }
    msg = parse_event(event)
    assert msg.text == "What was our total revenue in March 2026?"
    assert msg.channel == "C1"
    assert msg.thread_ts == "1700000000.000100"
    assert msg.thread_id == "C1:1700000000.000100"
    assert msg.user_id == "U42"


def test_mention_inside_a_thread_keeps_the_thread():
    event = {
        "type": "app_mention",
        "text": "<@U0BOT> And in May?",
        "user": "U42",
        "channel": "C1",
        "ts": "1700000099.000200",
        "thread_ts": "1700000000.000100",
    }
    msg = parse_event(event)
    assert msg.thread_ts == "1700000000.000100"
    assert msg.thread_id == "C1:1700000000.000100"


def test_direct_message_is_parsed():
    event = {
        "type": "message",
        "channel_type": "im",
        "text": "How many trials started in September 2026?",
        "user": "U42",
        "channel": "D1",
        "ts": "1700000000.000300",
    }
    msg = parse_event(event)
    assert msg.text == "How many trials started in September 2026?"
    assert msg.thread_id == "D1:1700000000.000300"


def test_events_from_bots_are_ignored():
    event = {
        "type": "message",
        "channel_type": "im",
        "text": "Working on it...",
        "bot_id": "B1",
        "channel": "D1",
        "ts": "1",
    }
    assert parse_event(event) is None


def test_top_level_channel_messages_without_a_mention_are_ignored():
    event = {"type": "message", "channel_type": "channel", "text": "lunch?", "user": "U42", "channel": "C1", "ts": "1"}
    assert parse_event(event) is None
    assert parse_event({**event, "thread_ts": "1"}) is None


THREAD_REPLY = {
    "type": "message",
    "channel_type": "channel",
    "text": "And in May?",
    "user": "U42",
    "channel": "C1",
    "ts": "100.9",
    "thread_ts": "100.1",
}


def test_a_channel_thread_reply_without_a_mention_is_parsed_as_unmentioned():
    msg = parse_event(THREAD_REPLY)
    assert (msg.text, msg.thread_id, msg.unmentioned) == ("And in May?", "C1:100.1", True)
    assert parse_event({**THREAD_REPLY, "channel_type": "group"}).unmentioned


def test_mentions_and_direct_messages_are_not_unmentioned():
    mention = {"type": "app_mention", "text": "<@U0BOT> And in May?", "user": "U42", "channel": "C1", "ts": "2", "thread_ts": "1"}
    direct = {"type": "message", "channel_type": "im", "text": "And in May?", "user": "U42", "channel": "D1", "ts": "2", "thread_ts": "1"}
    assert parse_event(mention).unmentioned is False
    assert parse_event(direct).unmentioned is False


@pytest.mark.parametrize("text", ["<@U0BOT> And in May?", "<@U777> can you check this?", "thanks <@U777|ana>!"])
def test_a_thread_message_event_that_mentions_anyone_is_ignored(text):
    # A mention of the bot also arrives as app_mention, which answers it; a mention of someone else is for them.
    assert parse_event({**THREAD_REPLY, "text": text}) is None


def test_edits_and_other_subtypes_are_ignored():
    event = {
        "type": "message",
        "subtype": "message_changed",
        "channel_type": "im",
        "channel": "D1",
        "ts": "1",
    }
    assert parse_event(event) is None
