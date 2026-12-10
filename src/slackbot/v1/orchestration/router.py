"""Router: decide whether to answer, ask what the user means, or refuse.

Round 1 always answers, with every table. Round 2 adds ask and refuse, table picking,
and the thread's earlier question as context.
"""

from dataclasses import dataclass, field
from typing import Literal

from slackbot.v1.analysis_engine.semantic_layer import TABLES

Action = Literal["answer", "ask", "refuse"]


@dataclass
class Decision:
    """The router's decision.

    Attributes
    ----------
    action : {"answer", "ask", "refuse"}
    question : str
        The question to send to the engine.
    tables : list of str
        The tables the engine may use.
    context : str | None
        What the thread has already settled, for follow-ups.
    text : str | None
        The reply itself, for ask and refuse.
    """

    action: Action
    question: str
    tables: list[str] = field(default_factory=lambda: list(TABLES))
    context: str | None = None
    text: str | None = None


def route(question: str, thread_id: str | None = None) -> Decision:
    """Route a clean question.

    Parameters
    ----------
    question : str
        The question with mentions removed.
    thread_id : str | None
        The thread key, used by thread memory from round 2.

    Returns
    -------
    Decision
    """
    return Decision(action="answer", question=question)
