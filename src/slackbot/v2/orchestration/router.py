"""Router: decide whether to answer, ask a clarifying question, or refuse.

Round 1 always answers. Round 2 replaces ``route`` with one LLM call that
can also ask or refuse, and adds the thread's state to ``question``.
"""

from dataclasses import dataclass
from typing import Literal

Action = Literal["answer", "ask", "refuse"]


@dataclass(frozen=True)
class Decision:
    """The router's verdict.

    Attributes
    ----------
    action : {"answer", "ask", "refuse"}
        What the bot does next.
    question : str
        The question for the analysis engine when ``action`` is "answer".
    text : str or None
        The reply itself when ``action`` is "ask" or "refuse".
    """

    action: Action
    question: str
    text: str | None = None


def route(question: str, thread_id: str | None = None) -> Decision:
    """Route a clean question.

    Parameters
    ----------
    question : str
        The question, with mentions stripped.
    thread_id : str or None
        The Slack thread, for follow-ups (unused in round 1).

    Returns
    -------
    Decision
        Always "answer" with the question unchanged, in round 1.
    """
    return Decision(action="answer", question=question)
