from slackbot.v1.intake.parser import clean_question, parse_event


def test_clean_question_strips_mentions_and_whitespace():
    assert clean_question("<@U123ABC>  How many users signed up in 2024? ") == (
        "How many users signed up in 2024?"
    )


def test_clean_question_strips_labeled_mention_and_unescapes():
    assert clean_question("<@U1|bot> revenue &lt; 10 &amp; &gt; 5") == "revenue < 10 & > 5"


def test_parse_event_channel_mention_starts_thread_on_message_ts():
    event = {
        "type": "app_mention",
        "text": "<@UBOT> How many trials started in September 2026?",
        "user": "U42",
        "channel": "C9",
        "ts": "111.222",
    }
    message = parse_event(event)
    assert message.question == "How many trials started in September 2026?"
    assert message.channel == "C9"
    assert message.thread_ts == "111.222"
    assert message.thread_id == "C9:111.222"
    assert message.user_id == "U42"


def test_parse_event_reply_in_thread_keeps_thread_ts():
    event = {"text": "<@UBOT> And in May?", "user": "U42", "channel": "C9", "ts": "333.444", "thread_ts": "111.222"}
    message = parse_event(event)
    assert message.thread_ts == "111.222"
    assert message.thread_id == "C9:111.222"


def test_parse_event_ignores_bot_messages():
    event = {"text": "pong", "bot_id": "B1", "user": "UBOT", "channel": "D1", "ts": "1.0"}
    assert parse_event(event) is None


def test_parse_event_ignores_subtypes_and_empty_text():
    assert parse_event({"subtype": "message_changed", "channel": "D1", "ts": "1.0"}) is None
    assert parse_event({"text": "<@UBOT>", "user": "U1", "channel": "C1", "ts": "1.0"}) is None


def test_parse_event_keeps_a_thread_reply_also_sent_to_the_channel():
    event = {"subtype": "thread_broadcast", "text": "And in May?", "user": "U1", "channel": "C9", "ts": "2.0", "thread_ts": "1.0"}
    assert parse_event(event).thread_id == "C9:1.0"
