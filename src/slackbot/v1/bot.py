"""v1's entry point without Slack: ``answer()`` runs a question through the four subsystems.

Intake (clean the question, input guardrails) -> Orchestration (thread memory, router)
-> Analysis Engine (PandasAI) -> Response (format). Each stage's seconds are logged for
every question. Importing this module reads no tokens and connects to nothing.
"""

import logging
import time
from contextlib import contextmanager

from slackbot.contract import BotReply
from slackbot.v1.analysis_engine import engine
from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.intake.guardrails import screen
from slackbot.v1.intake.parser import clean_question
from slackbot.v1.orchestration import router
from slackbot.v1.orchestration.memory import ThreadMemory, Turn
from slackbot.v1.response.formatter import format_reply

logger = logging.getLogger(__name__)

EMPTY_TEXT = "What would you like to know about Beam's data?"
ROWS = {"chart": "dataframe", "table": "dataframe"}

_memory = ThreadMemory()


@contextmanager
def _stage(timings: dict, name: str):
    start = time.perf_counter()
    try:
        yield
    finally:
        timings[name] = time.perf_counter() - start


def _log(timings: dict, started: float, reply: BotReply, question: str) -> None:
    stages = ", ".join(f"{name} {seconds:.2f}s" for name, seconds in timings.items())
    total = time.perf_counter() - started
    logger.info("Answered in total %.2fs (%s), route %s: %.80s", total, stages, reply["route"], question)


def warm_up() -> None:
    """Do the slow one-time work before the first question (the Slack app calls this at startup)."""
    engine.warm_up()
    router.warm_up()


def answer(question: str, thread_id: str | None = None, user_id: str | None = None) -> BotReply:
    """Answer one question about Beam's data.

    Parameters
    ----------
    question : str
        The question; a leading @mention is removed.
    thread_id : str | None
        A key for the conversation thread (the Slack app passes ``"<channel>:<thread_ts>"``);
        follow-ups in the same thread build on its last question.
    user_id : str | None
        Who asked.

    Returns
    -------
    BotReply
        The reply text, its route, the SQL that ran, and a chart path if any.
    """
    started = time.perf_counter()
    timings: dict[str, float] = {}

    with _stage(timings, "intake"):
        question = clean_question(question)
        refusal = screen(question) if question else None
    if not question:
        return BotReply(text=EMPTY_TEXT, route="ask", sql=None, chart_path=None)
    if refusal is not None:
        reply = BotReply(text=refusal.text, route="refuse", sql=None, chart_path=None)
        _memory.remember(thread_id, Turn(question, reply["text"], "refuse"))
        _log(timings, started, reply, question)
        return reply

    with _stage(timings, "router"):
        decision = router.route(question, previous=_memory.get(thread_id))

    if decision.action != "answer":
        reply = BotReply(text=decision.text, route=decision.action, sql=None, chart_path=None)
    else:
        with _stage(timings, "engine"):
            try:
                result = engine.run(decision.question, decision.tables, decision.context, ROWS.get(decision.output))
            except Exception as exc:  # noqa: BLE001 - setup failures (env, DB) become an error reply
                logger.warning("Engine setup failed with %s", type(exc).__name__)
                result = EngineResult(kind="error", value=None, sql=None, error=type(exc).__name__)
        with _stage(timings, "response"):
            reply = format_reply(result, decision).reply

    if decision.remember:
        worked_on = decision.question if decision.action == "answer" else question
        _memory.remember(thread_id, Turn(worked_on, reply["text"], reply["route"], reply["sql"]))
    _log(timings, started, reply, question)
    return reply
