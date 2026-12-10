"""v1's entry point without Slack: ``answer()`` runs a question through the four subsystems.

Intake (clean the question, input guardrails) -> Orchestration (thread memory, answer
cache, router) -> Analysis Engine (PandasAI) -> Response (output checks, formatter,
logger). Each question's seconds per stage are logged, and every question goes to
logs/v1_questions.jsonl. Importing this module reads no tokens and connects to nothing.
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
from slackbot.v1.orchestration.cache import AnswerCache, Cached, normalize
from slackbot.v1.orchestration.memory import ThreadMemory, Turn
from slackbot.v1.response.checks import ERROR_TEXT, leaks_secret
from slackbot.v1.response.formatter import Formatted, format_reply
from slackbot.v1.response.logger import log_question

logger = logging.getLogger(__name__)

EMPTY_TEXT = "What would you like to know about Beam's data?"
NOTHING_TO_RESHAPE = "There's no earlier answer in this thread to change. What would you like to know?"
ROWS = {"chart": "dataframe", "table": "dataframe"}

_memory = ThreadMemory()
_cache = AnswerCache()


@contextmanager
def _stage(timings: dict, name: str):
    start = time.perf_counter()
    try:
        yield
    finally:
        timings[name] = time.perf_counter() - start


def warm_up() -> None:
    """Do the slow one-time work before the first question (the Slack app calls this at startup)."""
    engine.warm_up()
    router.warm_up()


def _reply(text: str, route: str, sql: str | None = None, chart_path: str | None = None) -> BotReply:
    return BotReply(text=text, route=route, sql=sql, chart_path=chart_path)


def _format(record: dict, *args, **kwargs) -> Formatted:
    """``format_reply``, or an error reply if it fails, so the person always gets an answer."""
    try:
        return format_reply(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - e.g. a chart of all-NaN rows; say it failed, don't go silent
        logger.warning("Formatting the reply failed with %s", type(exc).__name__)
        record["error"] = type(exc).__name__
        return Formatted(_reply(ERROR_TEXT, "error"), None)


def _reshape(shape: str, previous: Turn | None, record: dict) -> tuple[BotReply, Turn | None]:
    """Show the thread's last answer another way, without running the question again."""
    if previous is None or previous.result is None:
        return _reply(NOTHING_TO_RESHAPE, "ask"), None
    if shape == "sql":
        if not previous.sql:
            return _reply("The last answer didn't run any SQL.", "answer"), None
        return _reply(f"Here's the SQL behind the last answer:\n```\n{previous.sql}\n```", "answer", previous.sql), None
    formatted = _format(record, previous.result, previous.decision, wording=previous.wording, shape=shape)
    reply = formatted.reply
    if reply["route"] != "answer":
        return reply, None
    turn = Turn(previous.question, reply["text"], reply["route"], reply["sql"], previous.result, previous.decision,
                previous.wording)
    return reply, turn


def answer(question: str, thread_id: str | None = None, user_id: str | None = None) -> BotReply:
    """Answer one question about Beam's data.

    Parameters
    ----------
    question : str
        The question; a leading @mention is removed.
    thread_id : str | None
        A key for the conversation thread (the Slack app passes ``"<channel>:<thread_ts>"``);
        follow-ups and "show it as a table" in the same thread build on its last answer.
    user_id : str | None
        Who asked.

    Returns
    -------
    BotReply
        The reply text, its route, the SQL that ran, and a chart path if any.
    """
    started = time.perf_counter()
    timings: dict[str, float] = {}
    record = {"thread_id": thread_id, "user_id": user_id, "question": question}

    with _stage(timings, "intake"):
        question = clean_question(question)
        refusal = screen(question) if question else None
    if not question:
        return _finish(_reply(EMPTY_TEXT, "ask"), None, thread_id, started, timings, record)
    if refusal is not None:
        reply = _reply(refusal.text, "refuse")
        return _finish(reply, Turn(question, reply["text"], "refuse"), thread_id, started, timings, record)

    previous = _memory.get(thread_id)
    asked_key = f"q:{normalize(question)}"
    hit = _cache.get(asked_key) if previous is None else None
    if hit is not None:
        record["cache"] = "question"
        return _finish(hit.reply, _turn_from(hit), thread_id, started, timings, record)

    with _stage(timings, "router"):
        decision = router.route(question, previous=previous)
    record["standalone"], record["tables"] = decision.question, decision.tables

    if decision.action == "reshape":
        reply, turn = _reshape(decision.output, previous, record)
        return _finish(reply, turn, thread_id, started, timings, record)
    if decision.action != "answer":
        turn = Turn(question, decision.text, decision.action) if decision.remember else None
        return _finish(_reply(decision.text, decision.action), turn, thread_id, started, timings, record)

    before = router.before_data(decision)
    if before is not None:
        reply = _reply(before, "answer")
        return _finish(reply, Turn(decision.question, before, "answer"), thread_id, started, timings, record)

    standalone_key = f"s:{normalize(decision.question)}|{decision.output}"
    hit = _cache.get(standalone_key)
    if hit is not None:
        record["cache"] = "standalone"
        return _finish(hit.reply, _turn_from(hit), thread_id, started, timings, record)

    with _stage(timings, "engine"):
        try:
            result = engine.run(decision.question, decision.tables, decision.context, ROWS.get(decision.output))
        except Exception as exc:  # noqa: BLE001 - setup failures (env, DB) become an error reply
            logger.warning("Engine setup failed with %s", type(exc).__name__)
            result = EngineResult(kind="error", value=None, sql=None, error=type(exc).__name__)
    record["error"] = result.error
    with _stage(timings, "response"):
        formatted = _format(record, result, decision)
    reply = formatted.reply
    found = result.kind == "chart" or not engine.is_empty(result.value)
    if reply["route"] == "answer" and found and not leaks_secret(reply["text"], reply["sql"]):
        entry = Cached(reply, result, decision, formatted.wording)
        _cache.put(standalone_key, entry)
        if previous is None:
            _cache.put(asked_key, entry)
    turn = Turn(decision.question, reply["text"], reply["route"], reply["sql"], result, decision, formatted.wording)
    return _finish(reply, turn, thread_id, started, timings, record)


def _turn_from(hit: Cached) -> Turn:
    reply = hit.reply
    return Turn(hit.decision.question, reply["text"], reply["route"], reply["sql"], hit.result, hit.decision, hit.wording)


def _finish(reply: BotReply, turn: Turn | None, thread_id, started: float, timings: dict, record: dict) -> BotReply:
    """Remember the turn, log the question, and return the reply, unless it holds a secret value."""
    if leaks_secret(reply["text"], reply["sql"]):
        logger.warning("The reply held the value of a secret setting; sending an error reply instead")
        reply, turn, record["error"] = _reply(ERROR_TEXT, "error"), None, "SecretInReply"
    if turn is not None:
        _memory.remember(thread_id, turn)
    total = time.perf_counter() - started
    stages = ", ".join(f"{name} {seconds:.2f}s" for name, seconds in timings.items())
    logger.info("Answered in total %.2fs (%s), route %s: %.80s", total, stages, reply["route"], record["question"])
    log_question({
        **record,
        "route": reply["route"],
        "sql": reply["sql"],
        "answer": reply["text"],
        "chart_path": reply["chart_path"],
        "seconds": {**{name: round(s, 3) for name, s in timings.items()}, "total": round(total, 3)},
    })
    return reply
