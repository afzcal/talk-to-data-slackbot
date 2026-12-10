from slackbot.v2.orchestration.router import Decision, route


def test_round_one_router_always_answers_with_the_question_unchanged():
    decision = route("How many users signed up in 2024?", thread_id="C1:1")
    assert decision == Decision(action="answer", question="How many users signed up in 2024?")


def test_router_works_without_a_thread():
    assert route("How are we doing?").action == "answer"
