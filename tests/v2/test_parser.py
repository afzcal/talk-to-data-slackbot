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


def test_channel_messages_without_mention_are_ignored():
    event = {
        "type": "message",
        "channel_type": "channel",
        "text": "lunch?",
        "user": "U42",
        "channel": "C1",
        "ts": "1",
    }
    assert parse_event(event) is None


def test_edits_and_other_subtypes_are_ignored():
    event = {
        "type": "message",
        "subtype": "message_changed",
        "channel_type": "im",
        "channel": "D1",
        "ts": "1",
    }
    assert parse_event(event) is None
