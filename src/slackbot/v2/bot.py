"""v2's plain entry point: one question in, one ``BotReply`` out, no Slack needed.

Importing this module reads no tokens and connects to nothing. ``warm_up()``
starts the engine process and opens the database ahead of the first
question; without it, the first question that reaches the engine pays for that.
"""

import logging
import re
import time
from contextlib import contextmanager
from dataclasses import replace

from slackbot.contract import BotReply
from slackbot.v2 import env
from slackbot.v2.analysis_engine import engine
from slackbot.v2.analysis_engine.engine import EngineRequest, EngineResult
from slackbot.v2.intake import rules
from slackbot.v2.intake.parser import clean_question
from slackbot.v2.orchestration import router, thread_state
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.orchestration.thread_state import LastAnswer
from slackbot.v2.response import calculation, checks, formatter, leaks, sentence
from slackbot.v2.response import logger as question_log

logger = logging.getLogger(__name__)

MAX_FEEDBACK_CHARS = 1500
NEXT_LAYOUT = {"plain": "list", "table": "list", "list": "table", "chart": "table"}
SQL_BREAKS = re.compile(r"[ \t]+(?=(?:FROM|WHERE|GROUP BY|ORDER BY|HAVING|LIMIT|(?:LEFT |RIGHT |INNER |FULL )?JOIN|UNION)\b)")
NO_ANSWER_YET_TEXT = (
    "There's no answer of mine in this thread yet. Ask me a question about Beam's data first, "
    "for example: “What was our total revenue in August 2026?”"
)
FORGOTTEN_TEXT = (
    "I no longer have that answer's numbers in memory, because I was restarted since. "
    "Ask the question again and I'll show it the way you want."
)
NOTHING_TO_RESHAPE_TEXT = "That answer is plain text, so there's nothing to reshape. Ask me for the numbers behind it instead."


class _Stages:
    """Seconds spent in each stage of one question, for the log."""

    def __init__(self):
        self.started = time.monotonic()
        self.seconds: dict[str, float] = {}

    @contextmanager
    def stage(self, name: str):
        started = time.monotonic()
        try:
            yield
        finally:
            self.seconds[name] = self.seconds.get(name, 0.0) + time.monotonic() - started

    def finish(self, reply: BotReply, detail: str, record: dict) -> BotReply:
        """Log the question to the console and the question log, and return its reply.

        Every reply leaves through here, so this is also the last place a
        secret is looked for: a reply that carries one is held back.
        """
        leaked = leaks.found(reply["text"], reply["sql"])
        if leaked:
            reply, detail = _hold_back(leaked, record), "secret"
        total = time.monotonic() - self.started
        stages = " ".join(f"{name}={seconds:.2f}s" for name, seconds in self.seconds.items())
        logger.info("route=%s (%s) %s total=%.2fs", reply["route"], detail, stages, total)
        seconds = {name: round(value, 3) for name, value in self.seconds.items()} | {"total": round(total, 3)}
        question_log.log_question(
            record
            | {"route": reply["route"], "detail": detail, "sql": reply["sql"], "answer": reply["text"]}
            | {"chart": bool(reply["chart_path"]), "seconds": seconds}
        )
        return reply


def warm_up() -> float:
    """Get ready before the first question: LiteLLM, the engine process, the database, and the tables.

    Returns
    -------
    float
        Seconds it took.
    """
    started = time.monotonic()
    env.load()
    router.warm_up()
    engine.warm_up()
    seconds = time.monotonic() - started
    logger.info("Warm-up took %.1fs", seconds)
    return seconds


def pretty_sql(sql: str) -> str:
    """Lay a query out for reading: one clause and one selected column per line, outside brackets only.

    Only whitespace changes, so a WHERE inside ``FILTER (...)`` stays where it is.
    A query that already comes in lines is left as written.
    """
    text, out, depth, i = sql.strip(), [], 0, 0
    if "\n" in text:
        return text
    while i < len(text):
        char = text[i]
        depth += (char == "(") - (char == ")")
        clause = SQL_BREAKS.match(text, i) if depth == 0 else None
        if clause:
            out.append("\n")
            i = clause.end()
            continue
        out.append(",\n " if char == "," and depth == 0 else char)
        i += 1
    return "".join(out)


def _plain(text: str, route: str) -> BotReply:
    return BotReply(text=text, route=route, sql=None, chart_path=None)


def _hold_back(leaked: list[str], record: dict) -> BotReply:
    """Replace a reply that carried a secret: log which one by name, forget the answer, and say nothing is shown."""
    logger.error("Held back a reply that carried the value of %s", ", ".join(leaked))
    record["held_back"] = leaked
    for store in (thread_state.STORE, thread_state.ANSWERS):
        store.pop(record.get("thread_id"))
    return formatter.secret_reply()


def _show_sql(thread_id: str | None) -> BotReply:
    """Reply with the query behind the thread's last answer."""
    last, state = thread_state.ANSWERS.get(thread_id), thread_state.STORE.get(thread_id)
    sql = (last.result.sql if last else None) or (state.sql if state else "")
    if not sql:
        return _plain(NO_ANSWER_YET_TEXT, "ask")
    source = f" ({last.result.source})" if last else ""
    text = f"Here's the query behind my last answer in this thread{source}:\n```\n{pretty_sql(sql)}\n```"
    return BotReply(text=text, route="answer", sql=sql, chart_path=None)


def _reformat(thread_id: str | None, layout: str) -> BotReply:
    """Show the thread's last answer in another layout, from memory: no router, no engine."""
    last = thread_state.ANSWERS.get(thread_id)
    if last is None:
        return _plain(FORGOTTEN_TEXT if thread_state.STORE.get(thread_id) else NO_ANSWER_YET_TEXT, "ask")
    if last.result.kind in ("string", "chart"):
        return _plain(NOTHING_TO_RESHAPE_TEXT, "ask")
    target = layout if layout in formatter.LAYOUTS else NEXT_LAYOUT.get(last.layout, "list")
    shown = formatter.present(last.result, last.decision, layout=target)
    if target == "chart" and shown.layout != "chart":
        return _plain(formatter.NOTHING_TO_PLOT_TEXT, "ask")
    reply = formatter.compose(last.sentence, shown, last.decision, last.result, last.calculation)
    last.layout = shown.layout
    return reply


def _ask_engine(decision: Decision) -> tuple[EngineResult, list, list[str], int]:
    """Run the engine, and once more with the reason fed back if it errs or a check fails.

    Returns
    -------
    tuple
        The last result, its checks, why each retry happened, and the tokens used.
    """
    request = EngineRequest(
        question=decision.question,
        metric=decision.metric,
        definition=decision.definition,
        period=decision.period,
        filters=decision.filters,
        shape=decision.shape,
        verified_id=decision.verified_id,
        period_start=decision.period_start,
        period_end=decision.period_end,
    )
    result = engine.run_question(request)
    outcome = checks.run(result, decision) if result.kind != "error" else []
    retries, tokens = list(result.retries), result.tokens
    reason = result.error if result.kind == "error" else checks.feedback(outcome)
    if reason and formatter.failure_kind(reason) != "limit":
        why = reason.replace("\n", " ")
        logger.info("Retrying the engine once: %s", why)
        retries.append(why)
        feedback = f"{why} The SQL was: {result.sql}" if result.sql else why
        result = engine.run_question(replace(request, verified_id="", feedback=feedback[:MAX_FEEDBACK_CHARS]))
        outcome = checks.run(result, decision) if result.kind != "error" else []
        retries += list(result.retries)
        tokens += result.tokens
    return result, outcome, retries, tokens


def answer(question: str, thread_id: str | None = None, user_id: str | None = None) -> BotReply:
    """Answer one question through Intake, Orchestration, Analysis Engine, and Response.

    Parameters
    ----------
    question : str
        The message text; any @mention is stripped.
    thread_id : str or None
        ``channel:thread_ts`` of the Slack thread, for follow-ups.
    user_id : str or None
        Who asked. The per-user rate limit applies in the Slack app, not here.

    Returns
    -------
    BotReply
        The reply text, its route, the SQL behind it, and a chart path if any.
    """
    stages = _Stages()
    with stages.stage("intake"):
        clean = clean_question(question)
        rule = rules.check(clean)
        request = None if rule is not None else rules.thread_request(clean)
    record = {"thread_id": thread_id, "question": clean}
    if rule is not None:
        return stages.finish(_plain(rule.text, rule.route), rule.rule, record)
    if request is not None:
        with stages.stage("response"):
            reply = _show_sql(thread_id) if request[0] == "sql" else _reformat(thread_id, request[1])
        return stages.finish(reply, f"rule:{request[0]}", record)

    with stages.stage("router"):
        pending = thread_state.PENDING.pop(thread_id)
        decision = router.route(clean, thread_state.STORE.get(thread_id), pending=pending)
    record["tokens"] = {"router": decision.tokens}
    if decision.action == "reformat":
        with stages.stage("response"):
            reply = _reformat(thread_id, decision.layout)
        return stages.finish(reply, "router:reformat", record)
    if decision.action != "answer":
        text = formatter.strip_links(decision.text or "")
        if decision.action == "ask" and thread_id:
            thread_state.PENDING.set(thread_id, text)
        return stages.finish(_plain(text, decision.action), "router", record)
    logger.info("Engine question: %s [%s]", decision.question, decision.period or "no period")

    with stages.stage("engine"):
        result, outcome, retries, engine_tokens = _ask_engine(decision)
    record |= {
        "engine_question": decision.question,
        "metric": decision.metric,
        "period": decision.period,
        "verified_id": decision.verified_id,
        "source": result.source,
        "checks": [{"name": check.name, "ok": check.ok} for check in outcome],
        "retries": retries,
        "error": result.error,
        "rows": len(result.value) if result.kind == "dataframe" else int(result.kind in ("number", "string")),
        "prompt": result.prompt,
    }
    record["tokens"]["engine"] = engine_tokens
    with stages.stage("response"):
        failed = [check for check in outcome if not check.ok]
        if result.kind != "error" and [check.name for check in failed] == ["not_empty"]:
            # Empty twice is an answer, not a broken query.
            reply = formatter.none_found(decision, result)
        elif result.kind == "error" or failed:
            reply = formatter.failure_reply(result, failed)
        else:
            try:
                shown = formatter.present(result, decision)
                # Every cell, not only the rows a table shows: a chart draws them all, and the sentence writer sees them.
                cells = [cell for row in shown.rows for cell in row]
                leaked = leaks.found(result.sql, shown.text, *(column.header for column in shown.columns), *cells)
                if leaked:
                    return stages.finish(_hold_back(leaked, record), "secret", record)
                opening = sentence.write(decision.question, decision, shown)
                record["tokens"]["sentence"] = opening.tokens
                record["sentence_by"] = opening.written_by
                worked_out = calculation.write(result.sql, shown)
                reply = formatter.compose(opening.text, shown, decision, result, worked_out)
            except Exception as exc:  # noqa: BLE001 - an odd result must not crash whoever called answer()
                logger.error("Couldn't lay out the result: %s", type(exc).__name__)
                record["error"] = f"layout: {type(exc).__name__}"
                unusable = EngineResult("error", None, result.sql, error=record["error"])
                return stages.finish(formatter.failure_reply(unusable, []), "error", record)
            if thread_id:
                thread_state.STORE.set(thread_id, decision.state(result.sql))
                thread_state.ANSWERS.set(thread_id, LastAnswer(result, decision, opening.text, shown.layout, worked_out))
    return stages.finish(reply, result.kind, record)
