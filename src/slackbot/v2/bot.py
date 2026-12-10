"""v2's plain entry point: one question in, one ``BotReply`` out, no Slack needed.

Importing this module reads no tokens and connects to nothing; PandasAI
loads on the first question.
"""

import logging
import time

from slackbot.contract import BotReply
from slackbot.v2.analysis_engine import engine
from slackbot.v2.analysis_engine.engine import EngineRequest
from slackbot.v2.intake.parser import clean_question
from slackbot.v2.orchestration import router, thread_state
from slackbot.v2.response.formatter import format_reply

logger = logging.getLogger(__name__)

EMPTY_TEXT = "Ask me a question about Beam's data, for example: How many users signed up in 2024?"


def answer(question: str, thread_id: str | None = None, user_id: str | None = None) -> BotReply:
    """Answer one question through Intake, Orchestration, Analysis Engine, and Response.

    Parameters
    ----------
    question : str
        The message text; any @mention is stripped.
    thread_id : str or None
        ``channel:thread_ts`` of the Slack thread, for follow-ups.
    user_id : str or None
        Who asked.

    Returns
    -------
    BotReply
        The reply text, its route, the SQL behind it, and a chart path if any.
    """
    started = time.monotonic()
    clean = clean_question(question)
    if not clean:
        return BotReply(text=EMPTY_TEXT, route="ask", sql=None, chart_path=None)
    decision = router.route(clean, thread_state.STORE.get(thread_id))
    if decision.action != "answer":
        reply = BotReply(text=decision.text or "", route=decision.action, sql=None, chart_path=None)
    else:
        request = EngineRequest(decision.question, decision.definition, decision.period, decision.shape)
        reply = format_reply(engine.run_question(request))
    logger.info("route=%s seconds=%.1f", reply["route"], time.monotonic() - started)
    return reply
