"""v1's entry point without Slack: ``answer()`` runs a question through the four subsystems.

Intake (clean the question) -> Orchestration (route) -> Analysis Engine (PandasAI)
-> Response (format). Importing this module reads no tokens and connects to nothing.
"""

import logging

from slackbot.contract import BotReply
from slackbot.v1.analysis_engine import engine
from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.intake.parser import clean_question
from slackbot.v1.orchestration import router
from slackbot.v1.response.formatter import format_reply

logger = logging.getLogger(__name__)

EMPTY_TEXT = "What would you like to know about Beam's data?"


def answer(question: str, thread_id: str | None = None, user_id: str | None = None) -> BotReply:
    """Answer one question about Beam's data.

    Parameters
    ----------
    question : str
        The question; a leading @mention is removed.
    thread_id : str | None
        A key for the conversation thread (the Slack app passes ``"<channel>:<thread_ts>"``).
    user_id : str | None
        Who asked.

    Returns
    -------
    BotReply
        The reply text, its route, the SQL that ran, and a chart path if any.
    """
    question = clean_question(question)
    if not question:
        return BotReply(text=EMPTY_TEXT, route="ask", sql=None, chart_path=None)

    decision = router.route(question, thread_id=thread_id)
    if decision.action != "answer":
        return BotReply(text=decision.text, route=decision.action, sql=None, chart_path=None)

    try:
        result = engine.run(decision.question, decision.tables, decision.context)
    except Exception as exc:  # noqa: BLE001 - setup failures (env, DB) become an error reply
        logger.warning("Engine setup failed with %s", type(exc).__name__)
        result = EngineResult(kind="error", value=None, sql=None, error=type(exc).__name__)
    return format_reply(result)
