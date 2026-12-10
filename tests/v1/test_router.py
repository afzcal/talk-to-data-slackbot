from slackbot.v1.analysis_engine.semantic_layer import TABLES
from slackbot.v1.orchestration.router import Decision, route


def test_round_one_router_always_answers_with_every_table():
    decision = route("How many users signed up in 2024?", thread_id="C1:1.0")
    assert decision == Decision(
        action="answer",
        question="How many users signed up in 2024?",
        tables=list(TABLES),
    )
    assert decision.context is None
    assert decision.text is None
