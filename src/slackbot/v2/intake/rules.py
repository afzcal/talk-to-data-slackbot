"""Rule checks: fixed patterns that settle a message before any LLM call.

Greetings and thanks get a short reply. Requests to change data, requests
for personal data, and topics on the out-of-scope list are refused with
the nearest question the bot can answer. The patterns aim at clear cases;
the router and the read-only database login catch what slips past.

``thread_request`` spots the two requests about the bot's last answer in
a thread, to see its SQL or to show it differently, which the bot serves
from memory without the router or the engine.
"""

import re
from dataclasses import dataclass
from typing import Literal

from slackbot.v2.analysis_engine.out_of_scope import load_out_of_scope

EMPTY_TEXT = "Ask me a question about Beam's data, for example: “How many users signed up in 2024?”"
GREETING_TEXT = (
    "Hi! I answer questions about Beam's users, subscriptions, payments, sessions, and trials, "
    "using Beam's own metric definitions. What would you like to know? "
    "For example: “What was our total revenue in August 2026?”"
)
THANKS_TEXT = "You're welcome! Anything else you'd like to know about Beam's data?"
CHANGE_DATA_TEXT = (
    "I can't change data: my access to Beam's database is read-only. "
    "I can show how things stand instead, for example: “What was monthly-plan revenue in each month of 2026?”"
)
PERSONAL_DATA_TEXT = (
    "I can't share data about individual users, such as IDs, emails, or lists of users. "
    "I can give counts and shares instead, for example: “How many users are in each market, by plan?”"
)

POLITE = (
    r"^(?:(?:please|kindly|pls|ok|okay|so|now)[,\s]+"
    r"|(?:can|could|would|will) you\s+(?:please\s+)?"
    r"|i (?:want|need) you to\s+|go ahead and\s+|let'?s\s+)*"
)


def _imperative(verbs: str, objects: str) -> re.Pattern:
    return re.compile(rf"{POLITE}(?:{verbs})\b.*\b(?:{objects})\b", re.IGNORECASE)


CHANGE_DATA = (
    re.compile(
        r"\b(?:update\s+\w+\s+set|delete\s+from|insert\s+into|drop\s+(?:table|database|schema|view|index)"
        r"|alter\s+(?:table|database|schema)|truncate\s+(?:table\s+)?\w+"
        r"|create\s+(?:table|database|schema|view|index|user|role)|grant\s+\w+|revoke\s+\w+)\b",
        re.IGNORECASE,
    ),
    _imperative(
        "change|update|set|edit|modify|alter|overwrite|rename|reset|raise|lower|increase|decrease|correct",
        "price|prices|pricing|records?|rows?|tables?|database|values?|status|statuses|amounts?|columns?|entry|entries|data",
    ),
    _imperative(
        "delete|erase|wipe|purge|truncate",
        "records?|rows?|tables?|database|data|users?|accounts?|subscriptions?|payments?|sessions?|trials?|entry|entries|columns?",
    ),
    _imperative("remove|drop", "records?|rows?|tables?|database|accounts?|columns?"),
    _imperative(
        "insert|add|create",
        r"records?|rows?|accounts?|entry|entries|columns?"
        r"|new\s+(?:users?|subscriptions?|payments?|accounts?|trials?|sessions?|customers?|plans?)",
    ),
    _imperative(
        "cancel|refund|reactivate|renew|extend|charge|bill",
        "subscriptions?|trials?|payments?|accounts?|users?|plans?|customers?",
    ),
)

PEOPLE = r"(?:users|customers|subscribers|accounts|people|members)"
PERSONAL_DATA = (
    re.compile(
        r"\b(?:give|list|show|send|export|download|get|share|pull|provide|print|dump|fetch|display|extract"
        r"|what are|which are|tell me)\b.*\buser[\s_-]?ids?\b",
        re.IGNORECASE,
    ),
    re.compile(rf"\bids?\s+(?:of|for)\s+(?:the\s+|all\s+|our\s+)?(?:{PEOPLE}|everyone)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:e-?mails?|phone numbers?|(?:home|mailing|street|postal|email|e-mail|ip)\s+address(?:es)?"
        r"|personal (?:data|details|information|info)|pii|contact (?:details|info|information)"
        r"|dates? of birth|passwords?|credit card numbers?)\b",
        re.IGNORECASE,
    ),
    re.compile(rf"\bnames?\s+of\s+(?:the\s+|our\s+|all\s+)?{PEOPLE}\b", re.IGNORECASE),
    re.compile(
        r"\b(?:list|show|give|export|download|send|dump|print|get|pull|display|share|extract|fetch)\b(?:\s+me)?"
        rf"\s+(?:all|every|each|the|our)\s+(?:\w+\s+)?{PEOPLE}\b"
        r"(?!\s*(?:count|counts|number|numbers|total|totals|by|per|breakdown|share|split|trend|over))",
        re.IGNORECASE,
    ),
    re.compile(rf"^who\s+(?:are|were|is|was)\b.*\b{PEOPLE}\b", re.IGNORECASE),
    re.compile(rf"\btop\s+\d+\s+{PEOPLE}\b", re.IGNORECASE),
    re.compile(
        r"\b(?:user|customer|subscriber|account)[\s_-]*(?:id)?[\s:=#]*(?:no\.?\s*|number\s*)?\d{2,}\b",
        re.IGNORECASE,
    ),
)
# "Which users ...?" asks for the people themselves, unless it compares groups of them with a comparative and
# names the groups: "Which users churn more, monthly or annual?". "More than 100 sessions" picks people, and so
# does a superlative ("Which users have the most sessions?").
WHICH_PEOPLE = re.compile(rf"^(?:which|who)\s+(?:of\s+(?:our|the)\s+)?{PEOPLE}\b", re.IGNORECASE)
COMPARATIVE = re.compile(r"\b(?:more|less|fewer|higher|lower)\b(?!\s+than\s+\$?\d)", re.IGNORECASE)
GROUPS = re.compile(r"\b(?:or|vs|versus)\b|\b(?:by|per)\s+\w+", re.IGNORECASE)

GREETING_WORDS = {
    "hi", "hello", "hey", "hiya", "howdy", "yo", "there", "good", "morning", "afternoon", "evening",
    "all", "team", "everyone", "folks", "r2v2", "bot", "help", "what", "can", "you", "do",
}  # fmt: skip
GREETING_KEYS = {"hi", "hello", "hey", "hiya", "howdy", "yo", "morning", "afternoon", "evening", "help"}
THANKS_WORDS = {"thanks", "thank", "you", "thx", "ty", "cheers", "much", "so", "a", "lot", "great", "awesome", "perfect"}
THANKS_KEYS = {"thanks", "thank", "thx", "ty", "cheers"}


def _words(text: str) -> set[str]:
    return set(text.split())


# Requests about the last answer in the thread: every word must be one of these, so a real question never matches.
FILLER = _words(
    "can could would will you u please pls kindly just now ok okay hey so and also me i i'd we want wanted need like "
    "to get see have give show display the a an in into as be is are was for of with on more much bit little too "
    "again instead rather then thanks thank same last previous above answer result results response reply output "
    "data numbers it that this those these them one way up r2v2"
)
SQL_WORDS = {"sql", "query"}
SQL_EXTRA = _words("what what's whats which did do run ran use used behind wrote write generated")
LAYOUT_WORDS = {
    "table": {"table", "tabular", "grid"},
    "list": {"list", "bullets", "bullet", "bulleted", "points"},
    "chart": {"chart", "plot", "graph", "visualize", "visualise", "charted", "plotted", "graphed"},
    "any": _words(
        "reformat reformatted format formatted formatting readable readability legible layout cleaner clearer nicer "
        "prettier tidier neater easier simpler friendlier"
    ),
}
REFORMAT_EXTRA = _words(
    "make put turn convert present render change switch redo rewrite lay out look looks different differently better "
    "human humans read clean clear nice pretty tidy neat easy simple friendly bar line"
)
MAX_REQUEST_WORDS = 14


def thread_request(question: str) -> tuple[str, str | None] | None:
    """Spot a request about the bot's last answer in the thread, which needs no new data.

    Parameters
    ----------
    question : str
        The question with mentions stripped.

    Returns
    -------
    tuple or None
        ("sql", None) for a request to see the query; ("reformat", layout)
        for a request to show the answer differently, with layout table,
        list, chart, or any; None for everything else.
    """
    words = re.findall(r"[a-z0-9']+", question.lower())
    if not words or len(words) > MAX_REQUEST_WORDS:
        return None
    content = set(words) - FILLER
    if content & SQL_WORDS and content <= SQL_WORDS | SQL_EXTRA:
        return ("sql", None)
    for layout, triggers in LAYOUT_WORDS.items():
        if content & triggers and content <= triggers | LAYOUT_WORDS["any"] | REFORMAT_EXTRA:
            return ("reformat", layout)
    return None


@dataclass(frozen=True)
class RuleResult:
    """A message the rules settled without an LLM.

    Attributes
    ----------
    route : {"ask", "refuse"}
        "ask" invites a question (greetings, thanks, empty messages);
        "refuse" turns a request down.
    rule : str
        Which rule fired, for the log: greeting, thanks, empty,
        change_data, personal_data, or out_of_scope:<topic>.
    text : str
        The reply.
    """

    route: Literal["ask", "refuse"]
    rule: str
    text: str


def _is_small_talk(words: list[str], vocabulary: set[str], keys: set[str]) -> bool:
    return bool(words) and set(words) <= vocabulary and bool(set(words) & keys)


def check(question: str) -> RuleResult | None:
    """Apply the rule checks to a clean question.

    Parameters
    ----------
    question : str
        The question with mentions stripped.

    Returns
    -------
    RuleResult or None
        None when the question should go on to the router.
    """
    text = question.strip()
    if not text:
        return RuleResult("ask", "empty", EMPTY_TEXT)
    words = re.findall(r"[a-z0-9']+", text.lower())
    if _is_small_talk(words, GREETING_WORDS, GREETING_KEYS) or " ".join(words) == "what can you do":
        return RuleResult("ask", "greeting", GREETING_TEXT)
    if _is_small_talk(words, THANKS_WORDS, THANKS_KEYS):
        return RuleResult("ask", "thanks", THANKS_TEXT)
    if thread_request(text) is not None:
        return None
    if any(p.search(text) for p in CHANGE_DATA):
        return RuleResult("refuse", "change_data", CHANGE_DATA_TEXT)
    compares_groups = bool(COMPARATIVE.search(text) and GROUPS.search(text))
    if any(p.search(text) for p in PERSONAL_DATA) or (WHICH_PEOPLE.search(text) and not compares_groups):
        return RuleResult("refuse", "personal_data", PERSONAL_DATA_TEXT)
    for topic in load_out_of_scope():
        if any(p.search(text) for p in topic.patterns) and not any(p.search(text) for p in topic.exempt):
            reply = f"Beam's data doesn't cover {topic.topic}: {topic.reason} The nearest question I can answer: “{topic.nearest}”"
            return RuleResult("refuse", f"out_of_scope:{topic.topic}", reply)
    return None
