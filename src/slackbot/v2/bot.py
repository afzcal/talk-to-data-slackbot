"""v2's plain entry point: one question in, one ``BotReply`` out, no Slack needed.

Importing this module reads no tokens and connects to nothing. ``warm_up()``
loads PandasAI and opens the database ahead of the first question; without
it, the first question that reaches the engine pays for that.
"""

import logging
import time
from contextlib import contextmanager

from slackbot.contract import BotReply
from slackbot.v2 import env
from slackbot.v2.analysis_engine import engine
from slackbot.v2.analysis_engine.engine import EngineRequest
from slackbot.v2.intake import rules
from slackbot.v2.intake.parser import clean_question
from slackbot.v2.orchestration import router, thread_state
from slackbot.v2.response.formatter import format_reply

logger = logging.getLogger(__name__)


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
            self.seconds[name] = time.monotonic() - started

    def log(self, route: str, detail: str) -> None:
        stages = " ".join(f"{name}={seconds:.2f}s" for name, seconds in self.seconds.items())
        total = time.monotonic() - self.started
        logger.info("route=%s (%s) %s total=%.2fs", route, detail, stages, total)


def warm_up() -> float:
    """Get ready before the first question: LiteLLM, PandasAI, the database, and the tables.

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
    if rule is not None:
        stages.log(rule.route, rule.rule)
        return BotReply(text=rule.text, route=rule.route, sql=None, chart_path=None)

    with stages.stage("router"):
        decision = router.route(clean, thread_state.STORE.get(thread_id))
    if decision.action != "answer":
        stages.log(decision.action, "router")
        return BotReply(text=decision.text or "", route=decision.action, sql=None, chart_path=None)
    logger.info("Engine question: %s [%s]", decision.question, decision.period or "no period")

    with stages.stage("engine"):
        request = EngineRequest(
            decision.question, decision.metric, decision.definition, decision.period, decision.filters, decision.shape
        )
        result = engine.run_question(request)
    with stages.stage("response"):
        reply = format_reply(result, decision)
    if reply["route"] == "answer" and thread_id:
        thread_state.STORE.set(thread_id, decision.state())
    stages.log(reply["route"], result.kind)
    return reply
