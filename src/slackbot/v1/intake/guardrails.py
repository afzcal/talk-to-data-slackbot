"""Input Guardrails: refuse, before any model sees the question, what the bot must not handle.

Three kinds, from the design: requests to change data, requests for user-level personal
data, and questions about data Beam doesn't have. Each refusal offers the nearest thing
the bot can answer. The patterns favor precision; the router is the second line for
anything they miss.
"""

import re
from dataclasses import dataclass
from typing import Literal

Reason = Literal["change_data", "personal_data", "missing_data"]


@dataclass(frozen=True)
class Refusal:
    """Why a question is refused, and the reply that says so."""

    reason: Reason
    text: str


CHANGE_TEXT = (
    "I can't change data: I'm read-only, and so is my database login. "
    "I can answer questions about it, for example \"What was our revenue in August 2026?\""
)
PERSONAL_TEXT = (
    "I can't share data about individual users, such as user IDs or lists of users. "
    "I can give counts instead, by market (US, EU, India, or Rest), device, or plan, "
    "for example \"How many users are in the EU?\""
)

_IMPERATIVE_PREFIX = r"^\s*(please\s+|(can|could|would|will)\s+you\s+(please\s+)?|go ahead and\s+|i (want|need) you to\s+)?"
# A command needs an object ("cancel my subscription", "set the price"), so "Cancel rate by plan" and
# "Set up a chart" are questions, not commands.
_OBJECT = (
    r"\s+(the|a|an|my|our|their|his|her|its|this|that|these|those|all|every|each|any|some|it|them"
    r"|users?|customers?|subscribers?|subscriptions?|payments?|trials?|sessions?|accounts?|plans?|prices?"
    r"|records?|rows?|data|tables?|status)\b"
)
_CHANGE = [
    re.compile(
        _IMPERATIVE_PREFIX + r"(change|update|delete|modify|edit|alter|truncate|rename|reset|overwrite|set|cancel|refund"
        r"|deactivate|ban|insert)" + _OBJECT,
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(insert\s+into|delete\s+from|update\s+\w+\s+set|drop\s+(table|database|schema)|alter\s+table"
        r"|truncate\s+table|create\s+(table|index|view)|grant\s+\w+\s+on)\b",
        re.IGNORECASE,
    ),
]

# A request for a number about users ("how many user IDs ...") is fine; a list of them is not.
_COUNTING = re.compile(
    r"\b(how many|number of|count of|share of|percent(age)? of|proportion of|fraction of)\b", re.IGNORECASE
)
# A measure of a group ("the churn rate for users who signed up in 2025") is about the group, not the people.
_MEASURE = re.compile(
    r"\b(how much|how long|rates?|average|avg|mean|median|revenue|churn|share|total|sum|percent(age)?|proportion"
    r"|ratio|conversion|retention|length)\b",
    re.IGNORECASE,
)
_WHO = (
    r"who\s+(were|was|signed|churned|cancel+ed|paid|bought|subscribed|used|uses|has|have|had|joined|left|converted"
    r"|listened|read)\b"
)
_GROUP_WHO = re.compile(r"\b(users|customers|subscribers|members|people|ones|those|everyone|anyone)\s+" + _WHO, re.IGNORECASE)
_PERSONAL_ALWAYS = [
    re.compile(
        r"\b(e-?mails?|email addresses|phone numbers?|home addresses|street addresses|ip addresses|passwords?"
        r"|credit card numbers?|card numbers|dates? of birth|full names|first names|last names)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(names|e-?mails?|phones?|addresses) of (the |our |all )?(users|customers|subscribers|people)\b", re.IGNORECASE),
    re.compile(r"\b(user|customer|subscriber)\s*(#|no\.?|number|id)?\s*\d{2,}\b|\buser_id\s*=", re.IGNORECASE),
]
_PERSONAL_UNLESS_COUNTING = [
    re.compile(r"\buser[\s_-]?ids?\b", re.IGNORECASE),
    re.compile(
        r"\b(list|export|dump|download)\b.{0,40}\b(users|customers|subscribers|members|people|everyone)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(which|what) (users|customers|subscribers|members|people)\b", re.IGNORECASE),
    re.compile(r"\b" + _WHO, re.IGNORECASE),
    re.compile(r"\bwho\s+(are|is)\s+(the |our )?(\w+ )?(users|customers|subscribers|members|people)\b", re.IGNORECASE),
    re.compile(r"\b(user|customer|subscriber)[\s-]level\b|\bindividual (users|customers|subscribers|records|rows)\b", re.IGNORECASE),
]

_MISSING = [
    (
        re.compile(r"\b(refunds?|refunded|refunding|chargebacks?)\b", re.IGNORECASE),
        ("Beam's data has no refunds: payments record cash collected. "
        "I can show revenue by month or by payment method instead."),
    ),
    (
        re.compile(
            r"\b(ad spend|ads|advertising|marketing|campaigns?|cac|customer acquisition costs?|acquisition costs?"
            r"|cost per (acquisition|install|signup|lead|click)|cpa|cpc|cpm|roas|utm|traffic sources?"
            r"|acquisition channels?|referrals?)\b",
            re.IGNORECASE,
        ),
        "Beam's data has no ad spend or marketing data. I can show signups by market, device, or month instead.",
    ),
    (
        re.compile(
            r"\b(profits?|profitability|margins?|expenses|operating costs?|cogs|ebitda|salar(y|ies)|payroll"
            r"|headcount|employees|burn rate|cash flow)\b",
            re.IGNORECASE,
        ),
        ("Beam's data has no costs, so no profit or margins. "
        "I can show revenue by month, plan, or payment method instead."),
    ),
    (
        re.compile(
            r"\b(plan changes?|changed plans?|changing plans?|switch(ed|es|ing)? plans?|upgrades?|upgraded|upgrading"
            r"|downgrades?|downgraded|downgrading|switch(ed|ing)? (from|to) (the )?(free|monthly|annual))\b",
            re.IGNORECASE,
        ),
        ("Beam's data doesn't record plan changes: each user has one subscription. "
        "I can show subscriptions by plan, new paid subscriptions, or churn by plan instead."),
    ),
    (
        re.compile(r"\b(genres?|artists?|albums?|songs?|playlists?|podcasts?|episodes?|authors?)\b", re.IGNORECASE),
        ("Beam's data has no content, such as titles, artists, or genres. Sessions record the activity type "
        "(browse, listen, or read), so I can show sessions or minutes by activity instead."),
    ),
    (
        re.compile(
            r"\b(nps|net promoter|satisfaction|csat|surveys?|(app|user|customer|store) reviews?|ratings?"
            r"|support tickets?|complaints?)\b",
            re.IGNORECASE,
        ),
        ("Beam's data has no ratings, reviews, surveys, or support tickets. "
        "I can show churn or session activity instead."),
    ),
    (
        re.compile(
            r"\b(gender|genders|demographics?|age groups?|age brackets?|cit(y|ies))\b"
            r"|\b(users?|customers?|subscribers?)'?s?\s+ages?\b",
            re.IGNORECASE,
        ),
        ("Beam's data has no age, gender, or city: each user has a market (US, EU, India, or Rest) "
        "and a signup device. I can break users down by those instead."),
    ),
    (
        re.compile(r"\b(forecasts?|forecasting|projections?|projected)\b|\b(in|for|during|by|of)\s+20(2[7-9]|[3-9]\d)\b", re.IGNORECASE),
        ("The data ends on 2026-09-24, so I can't see later dates or make forecasts. "
        "I can show the trend through August 2026, the latest complete month."),
    ),
]


def _asks_for_people(question: str) -> bool:
    """True for a request for the people themselves (a list, IDs, or "who ..."), not a number about them."""
    if _COUNTING.search(question):
        return False
    if _MEASURE.search(question):
        question = _GROUP_WHO.sub(lambda match: match.group(1), question)
    return any(p.search(question) for p in _PERSONAL_UNLESS_COUNTING)


def screen(question: str) -> Refusal | None:
    """Return a refusal if the question must not reach the model, else None.

    Parameters
    ----------
    question : str
        The clean question.

    Returns
    -------
    Refusal | None
    """
    if any(p.search(question) for p in _CHANGE):
        return Refusal("change_data", CHANGE_TEXT)
    if any(p.search(question) for p in _PERSONAL_ALWAYS) or _asks_for_people(question):
        return Refusal("personal_data", PERSONAL_TEXT)
    for pattern, text in _MISSING:
        if pattern.search(question):
            return Refusal("missing_data", text)
    return None
