from slackbot.v2.orchestration import thread_state
from slackbot.v2.orchestration.thread_state import (
    EVENT_TYPE,
    MAX_CHARS,
    MAX_SQL_CHARS,
    LastAnswer,
    ThreadState,
    ThreadStateStore,
    ThreadStore,
    latest_from_replies,
)

APRIL = ThreadState(
    metric="churn_rate",
    definition="Paid subscriptions ending in the month over paid subscriptions active in it.",
    period="April 2026",
    filters=("paid plans",),
    unit="percent",
    shape="number",
)
REVENUE = ThreadState(metric="revenue", definition="Cash collected.", period="2025", unit="usd", shape="chart")


def test_the_store_keeps_one_state_per_thread():
    store = ThreadStateStore()
    store.set("C1:1", APRIL)
    assert store.get("C1:1") == APRIL
    assert store.get("C1:2") is None
    assert store.get(None) is None


def test_the_store_forgets_the_least_recent_threads_past_its_size():
    store = ThreadStateStore(max_threads=2)
    store.set("a", APRIL)
    store.set("b", REVENUE)
    store.get("a")
    store.set("c", REVENUE)
    assert store.get("a") == APRIL
    assert store.get("b") is None


def test_state_round_trips_through_slack_message_metadata():
    metadata = APRIL.to_metadata()
    assert metadata["event_type"] == EVENT_TYPE
    assert all(isinstance(v, str) for v in metadata["event_payload"].values())
    assert ThreadState.from_metadata(metadata) == APRIL


def test_other_or_broken_metadata_is_ignored():
    assert ThreadState.from_metadata(None) is None
    assert ThreadState.from_metadata({"event_type": "something_else", "event_payload": {}}) is None
    assert ThreadState.from_metadata({"event_type": EVENT_TYPE, "event_payload": "oops"}) is None


def test_values_are_capped_so_a_thread_cannot_grow_the_prompt():
    state = ThreadState(metric="m" * 5000, definition="d", period="p", filters=tuple(str(i) for i in range(50)))
    assert len(state.metric) == MAX_CHARS
    assert len(state.filters) == 5


def test_rebuild_reads_only_the_bots_own_replies_newest_first():
    messages = [
        {"user": "U42", "text": "What was churn in April 2026?", "ts": "1"},
        {"bot_id": "B_R2V2", "user": "U_R2V2", "metadata": REVENUE.to_metadata(), "ts": "2"},
        {"bot_id": "B_R2V2", "user": "U_R2V2", "metadata": APRIL.to_metadata(), "ts": "3"},
        {"bot_id": "B_OTHER", "user": "U_OTHER", "metadata": REVENUE.to_metadata(), "ts": "4"},
        {"user": "U42", "metadata": REVENUE.to_metadata(), "ts": "5"},
        {"bot_id": "B_R2V2", "user": "U_R2V2", "text": "Working on it...", "ts": "6"},
    ]
    assert latest_from_replies(messages, bot_user_id="U_R2V2", bot_id="B_R2V2") == APRIL


def test_rebuild_finds_nothing_in_a_thread_without_answers():
    messages = [{"user": "U42", "text": "hi", "ts": "1"}]
    assert latest_from_replies(messages, bot_user_id="U_R2V2", bot_id="B_R2V2") is None


def test_prompt_form_lists_the_fields_only():
    assert APRIL.to_prompt() == {
        "metric": "churn_rate",
        "definition": "Paid subscriptions ending in the month over paid subscriptions active in it.",
        "period": "April 2026",
        "filters": ["paid plans"],
        "unit": "percent",
        "shape": "number",
    }


def test_the_state_carries_its_label_and_sql_in_metadata_but_not_into_the_prompt():
    state = ThreadState(metric="signups", definition="d", period="2024", label="signups", sql="SELECT COUNT(*) FROM users")
    payload = state.to_metadata()["event_payload"]
    assert (payload["label"], payload["sql"]) == ("signups", "SELECT COUNT(*) FROM users")
    assert ThreadState.from_metadata(state.to_metadata()) == state
    assert "sql" not in state.to_prompt() and "label" not in state.to_prompt()


def test_long_sql_is_capped_and_metadata_from_round_2_still_reads():
    assert len(ThreadState(metric="m", definition="d", period="p", sql="x" * 9000).sql) == MAX_SQL_CHARS
    old = {"event_type": EVENT_TYPE, "event_payload": {"metric": "revenue", "definition": "d", "period": "2025"}}
    assert ThreadState.from_metadata(old) == ThreadState(metric="revenue", definition="d", period="2025")


def test_a_thread_store_remembers_anything_per_thread_and_forgets():
    store = ThreadStore(max_threads=2)
    store.set("a", "Do you mean revenue or churn rate?")
    assert store.pop("a") == "Do you mean revenue or churn rate?"
    assert store.pop("a") is None and store.get("a") is None
    store.set("b", False)
    assert store.get("b") is False
    assert store.pop(None) is None


def test_the_shared_stores_keep_states_answers_pending_questions_and_replied_threads_apart():
    answer = LastAnswer(result="the result", decision="the decision", sentence="Revenue was $1.", layout="table")
    thread_state.ANSWERS.set("C1:1", answer)
    thread_state.PENDING.set("C1:1", "Which metric?")
    thread_state.REPLIED.set("C1:1", True)
    assert thread_state.STORE.get("C1:1") is None
    assert thread_state.ANSWERS.get("C1:1") is answer
    assert (thread_state.PENDING.get("C1:1"), thread_state.REPLIED.get("C1:1")) == ("Which metric?", True)
    assert thread_state.ANSWERS.max_threads < thread_state.STORE.max_threads
