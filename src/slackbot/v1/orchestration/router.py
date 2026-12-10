"""Router: decide whether to answer, ask what the user means, or refuse.

Greetings get an instant reply by rule. Everything else goes to one small LLM call that
returns JSON: the action, the tables the answer needs, the question rewritten to stand
alone (for follow-ups like "And in May?"), and how the answer should look. For a
follow-up, the previous question and its SQL go to the engine as context, so the
answer keeps the same definition and filters. If the call fails, the router fails closed:
the person is asked to try again, and the question never reaches the engine unscreened.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from typing import Literal

from slackbot.v1 import llm
from slackbot.v1.analysis_engine.semantic_layer import TABLES, summary
from slackbot.v1.orchestration.memory import Turn

logger = logging.getLogger(__name__)

Action = Literal["answer", "ask", "refuse", "reshape", "error"]
Output = Literal["number", "table", "chart", "text", "list", "sql"]
Unit = Literal["count", "usd", "percent", "minutes", "none"]
OUTPUTS = ("number", "table", "chart", "text")
UNITS = ("count", "usd", "percent", "minutes", "none")

GREETING = re.compile(
    r"^\s*(hi|hello|hey|hiya|howdy|yo|good (morning|afternoon|evening)|thanks|thank you|thx|ty|cheers|help"
    r"|what can you do)\b[\s!.,?]*(there|team|bot|all|everyone|again|so much|a lot)?[\s!.,?]*$",
    re.IGNORECASE,
)
PERIOD_WORD = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December|\d{4})\b",
    re.IGNORECASE,
)
BACK_REFERENCE = re.compile(
    r"\b(it|that|this|them|those|these|the (last |previous )?(answer|result|reply|numbers|table))\b", re.IGNORECASE
)
RESHAPES = [
    ("sql", re.compile(r"\b(sql|query)\b", re.IGNORECASE)),
    ("table", re.compile(r"\b(as|in|into) (a )?table\b|\btabulate\b", re.IGNORECASE)),
    ("chart", re.compile(r"\b(as|in|into) (a )?(chart|graph|plot)\b|^\s*(plot|chart|graph) (it|that|this|them)\b", re.IGNORECASE)),
    ("list", re.compile(r"\b(re-?format|readable|clearer|easier to read|as (a )?list|bullet)", re.IGNORECASE)),
]
# The rule-based reshape takes only short messages about the last answer. Anything that names a
# measure, a breakdown, or a period is a new question, so it goes to the LLM, which can still say "reshape".
MAX_RESHAPE_WORDS = 8
NEW_QUESTION = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December|\d{4}|years?|yearly"
    r"|months?|monthly|quarters?|weeks?|weekly|days?|daily|today|yesterday|ytd|q[1-4]|revenue|churn|signups?"
    r"|sign-ups?|users?|subscriptions?|payments?|sessions?|trials?|minutes|rates?|share|conversion|average|total"
    r"|markets?|countr(y|ies)|devices?|plans?|methods?|activity)\b",
    re.IGNORECASE,
)
SQL_REFERENCE = re.compile(r"\b(the|that|this|your|you|last|previous|it)\b", re.IGNORECASE)
THANKS = re.compile(r"\b(thanks|thank you|thx|ty|cheers)\b", re.IGNORECASE)
HELLO_TEXT = (
    "Hi! I answer questions about Beam's data: users, subscriptions, payments, sessions, and trials, "
    "through 2026-09-24. Try \"What was our total revenue in March 2026?\" or \"Plot monthly revenue for 2025.\""
)
THANKS_TEXT = "You're welcome. Ask me anything else about Beam's data."
ASK_TEXT = (
    "Which measure do you mean (for example revenue, signups, churn, or active users), "
    "and for which period?"
)
UNREADABLE_TEXT = "I couldn't read that question, please try again."
REFUSE_TEXT = (
    "I can't help with that. I answer questions about Beam's users, subscriptions, payments, sessions, "
    "and trials."
)
MAX_PREVIOUS_REPLY = 300
# The first day in each table (read-only check, 2026-12-10); a period that ends before it has no data there.
DATA_STARTS = {
    "users": date(2022, 1, 1),
    "subscriptions": date(2022, 1, 11),
    "payments": date(2022, 1, 12),
    "sessions": date(2022, 1, 12),
    "trials": date(2026, 8, 1),
}

ROUTER_PROMPT = """You are the router for Beam's data Slackbot. Beam is a streaming app. Its data runs from 2022-01-01 to 2026-09-24; treat 2026-09-24 as today. The latest complete month is August 2026.

Tables:
{tables}
Joins: payments.subscription_id = subscriptions.subscription_id; subscriptions, sessions, and trials link to users on user_id.

Decide what to do with the new message. Reply with a JSON object with these keys:
- "action": "answer" if the tables can answer it, "ask" if it's too vague to answer, "refuse" if it must not be answered, "reshape" if it asks to show the previous answer differently (as a table, chart, or list, or more readable) without changing what was asked.
- "reply": for ask or refuse, the message to send; otherwise "".
- "question": for answer, the full question to answer, standalone.
- "follow_up": true if the new message builds on the previous turn.
- "tables": the tables the answer needs.
- "output": "chart" if asked to plot or chart; "table" for a breakdown by group or by month; "text" if the answer is a name or category; otherwise "number". For reshape: "table", "chart", or "list".
- "unit": "percent" for shares and rates (churn, conversion, share of users); "usd" for money; "minutes" for durations; "count" for counts; otherwise "none".
- "assumed_period": only when the message names no period at all, the period you chose; otherwise "".
- "title": for a chart, a short title with its period; otherwise "".
- "period_end": when the message names a period, the day after it ends, as YYYY-MM-DD (2023 is 2024-01-01, Q1 2025 is 2025-04-01, May 2025 is 2025-06-01); otherwise "".
Leave out keys that would be empty or false.

Rules:
- Measures the tables' notes define (churn, revenue, signups, active users, trial conversion, and the like) are answered with that definition: never ask how to define them.
- Ask one short question back when the message names no measure or is too vague to answer ("How are we doing?", "Which market is doing best?"): which measure (for example revenue, signups, churn, or active users) and which period.
- Refuse requests to change data (the bot and its database login are read-only); requests for individual users or personal data, such as user IDs (offer counts by market, device, or plan); and questions about data Beam doesn't have, such as refunds, ad spend, costs, or plan changes (say it isn't in the data and offer the nearest question you can answer). Use one or two sentences.
- A follow-up ("And in May?", "What about India?", or an answer to your question back) becomes a full question that keeps the previous measure, definition, filters, and period, changing only what the new message changes.
- Amounts and rates over time (revenue, signups, churn, sessions, trials) need a period. If none is given, use August 2026 and put it in assumed_period. Questions about the whole user base, such as the share of users in a market, need no period.
- A month without a year means its latest one in the data: 2026 for January to September, 2025 for October to December."""


@dataclass
class Decision:
    """The router's decision.

    Attributes
    ----------
    action : {"answer", "ask", "refuse", "reshape", "error"}
    question : str
        The question for the engine, standalone.
    tables : list of str
        The tables the engine may use.
    context : str | None
        For follow-ups: the previous question and its SQL.
    text : str | None
        The reply itself, for ask, refuse, and error.
    output : {"number", "table", "chart", "text"}
        How the answer should look.
    unit : {"count", "usd", "percent", "minutes", "none"}
        The unit of the answer's numbers.
    assumed_period : str
        The period the router chose when the question gave none, to say so in the reply.
    title : str
        A chart title.
    period_end : str
        The day after the period asked about ends, as YYYY-MM-DD, or "".
    follow_up : bool
        Whether the question builds on the thread's previous turn.
    remember : bool
        False for greetings and router failures, which shouldn't replace the thread's last question.
    """

    action: Action
    question: str
    tables: list[str] = field(default_factory=lambda: list(TABLES))
    context: str | None = None
    text: str | None = None
    output: Output = "text"
    unit: Unit = "none"
    assumed_period: str = ""
    title: str = ""
    period_end: str = ""
    follow_up: bool = False
    remember: bool = True


@cache
def system_prompt() -> str:
    """The router's instructions, with one line per table from the semantic layer."""
    return ROUTER_PROMPT.format(tables="\n".join(f"- {table}: {summary(table)}" for table in TABLES))


def _call_llm(messages: list[dict]) -> str:
    return llm.complete_json(messages, max_tokens=300)


def warm_up() -> None:
    """Build the prompt and make one tiny LLM call, so the first question doesn't pay for either."""
    system_prompt()
    llm.warm_up()


def _messages(question: str, previous: Turn | None) -> list[dict]:
    content = f"New message: {question}"
    if previous is not None:
        reply = previous.reply[:MAX_PREVIOUS_REPLY]
        content = f"Previous turn in this thread:\nQuestion: {previous.question}\nBot: {reply}\n\n{content}"
    return [{"role": "system", "content": system_prompt()}, {"role": "user", "content": content}]


def follow_up_context(previous: Turn) -> str:
    """What the engine needs to keep a follow-up on the previous answer's definition."""
    lines = [f'This follows an earlier question in the same thread: "{previous.question}"']
    if previous.sql:
        lines.append(f"Its SQL was:\n{previous.sql}")
    lines.append("Keep the same definition and filters, and change only what the new question changes.")
    return "\n".join(lines)


def _pick_tables(names) -> list[str]:
    picked = {name for name in names or [] if name in TABLES} if isinstance(names, list) else set()
    if not picked:
        return list(TABLES)
    if {"payments", "users"} <= picked:
        picked.add("subscriptions")
    return [table for table in TABLES if table in picked]


def _assumed_period(value, question: str) -> str:
    """The router's assumed period, unless the message already names its month or year."""
    period = str(value or "").strip()
    words = PERIOD_WORD.findall(period)
    named = any(re.search(rf"\b{word}\b", question, re.IGNORECASE) for word in words)
    return "" if named else period


def reshape_request(message: str) -> str | None:
    """The shape asked for when a short message is about the last answer ("show it as a table"), else None."""
    if len(message.split()) > MAX_RESHAPE_WORDS or NEW_QUESTION.search(message):
        return None
    for shape, pattern in RESHAPES:
        reference = SQL_REFERENCE if shape == "sql" else BACK_REFERENCE
        if pattern.search(message) and reference.search(message):
            return shape
    return None


class RouterReplyError(ValueError):
    """The router's reply has no action it knows."""


def _parse(raw: str, question: str) -> Decision:
    data = json.loads(raw)
    action = data.get("action")
    if action not in ("answer", "ask", "refuse", "reshape"):
        raise RouterReplyError(f"unknown action {action!r}")
    if action == "reshape":
        shape = data.get("output") if data.get("output") in ("table", "chart", "list") else "list"
        return Decision("reshape", question, output=shape)
    reply = str(data.get("reply") or "").strip()
    if action == "ask":
        return Decision("ask", question, text=reply or ASK_TEXT)
    if action == "refuse":
        return Decision("refuse", question, text=reply or REFUSE_TEXT)
    return Decision(
        action="answer",
        question=str(data.get("question") or "").strip() or question,
        tables=_pick_tables(data.get("tables")),
        output=data.get("output") if data.get("output") in OUTPUTS else "text",
        unit=data.get("unit") if data.get("unit") in UNITS else "none",
        assumed_period=_assumed_period(data.get("assumed_period"), question),
        title=str(data.get("title") or "").strip(),
        period_end=_iso_date(data.get("period_end")),
        follow_up=data.get("follow_up") is True,
    )


def _iso_date(value) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return ""


def before_data(decision: Decision) -> str | None:
    """Say when the data starts if the period asked about ends before a needed table's first day, else None.

    Parameters
    ----------
    decision : Decision

    Returns
    -------
    str | None
        For example "Trials data starts in August 2026."
    """
    if not decision.period_end:
        return None
    end = date.fromisoformat(decision.period_end)
    missing = [table for table in decision.tables if table in DATA_STARTS and end <= DATA_STARTS[table]]
    if not missing:
        return None
    table = max(missing, key=DATA_STARTS.get)
    return f"{table.capitalize()} data starts in {DATA_STARTS[table]:%B %Y}."


def route(question: str, previous: Turn | None = None) -> Decision:
    """Route a clean question.

    Parameters
    ----------
    question : str
        The question with mentions removed, already past the input guardrails.
    previous : Turn | None
        The thread's last turn, from thread memory.

    Returns
    -------
    Decision
    """
    if GREETING.match(question):
        text = THANKS_TEXT if THANKS.search(question) else HELLO_TEXT
        return Decision("ask", question, text=text, remember=False)
    shape = reshape_request(question) if previous is not None and previous.route == "answer" else None
    if shape is not None:
        return Decision("reshape", question, output=shape)
    try:
        decision = _parse(_call_llm(_messages(question, previous)), question)
    except Exception as exc:  # noqa: BLE001 - fail closed: an unscreened question never reaches the engine
        logger.warning("Router failed with %s; asking the person to try again", type(exc).__name__)
        return Decision("error", question, text=UNREADABLE_TEXT, remember=False)
    if decision.follow_up and previous is not None and previous.route == "answer":
        decision.context = follow_up_context(previous)
    return decision
