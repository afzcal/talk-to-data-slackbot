from slackbot.v1.orchestration.memory import ThreadMemory, Turn

APRIL = Turn(
    question="What was the monthly churn rate for paid plans in April 2026?",
    reply="3.12%",
    route="answer",
    sql="SELECT 1",
)


def test_remembers_the_last_turn_per_thread():
    memory = ThreadMemory()
    memory.remember("C1:1.0", APRIL)
    memory.remember("C1:2.0", Turn("How are we doing?", "Which measure?", "ask"))
    assert memory.get("C1:1.0") == APRIL
    assert memory.get("C1:2.0").route == "ask"
    assert memory.get("C9:9.0") is None


def test_keeps_only_the_latest_turn():
    memory = ThreadMemory()
    memory.remember("C1:1.0", APRIL)
    may = Turn("What was the monthly churn rate for paid plans in May 2026?", "2.95%", "answer", "SELECT 2")
    memory.remember("C1:1.0", may)
    assert memory.get("C1:1.0") == may


def test_no_thread_means_no_memory():
    memory = ThreadMemory()
    memory.remember(None, APRIL)
    assert memory.get(None) is None


def test_oldest_threads_are_forgotten_past_the_cap():
    memory = ThreadMemory(max_threads=2)
    for thread in ("T1", "T2", "T3"):
        memory.remember(thread, APRIL)
    assert memory.get("T1") is None
    assert memory.get("T3") == APRIL


def test_a_turn_can_keep_the_answer_for_reshaping():
    memory = ThreadMemory()
    memory.remember("C1:1.0", Turn("q", "reply", "answer", "SELECT 1", result="result", decision="decision", wording="wording"))
    turn = memory.get("C1:1.0")
    assert (turn.result, turn.decision, turn.wording) == ("result", "decision", "wording")
