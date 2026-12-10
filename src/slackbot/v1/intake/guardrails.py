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
_CHANGE = [
    re.compile(
        _IMPERATIVE_PREFIX + r"(change(?!\s+(in|of|from|over)\b)|update(?!\s+(me|us|on)\b)|delete|modify|edit|alter"
        r"|truncate|rename|reset|overwrite|set|cancel|refund|deactivate|ban|insert)\b",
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
    re.compile(
        r"\bwho\s+(are|is|were|was|signed|churned|cancel+ed|paid|bought|subscribed|used|uses|has|have|had|joined"
        r"|left|converted|listened|read)\b",
        re.IGNORECASE,
    ),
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
    if any(p.search(question) for p in _PERSONAL_ALWAYS) or (
        not _COUNTING.search(question) and any(p.search(question) for p in _PERSONAL_UNLESS_COUNTING)
    ):
        return Refusal("personal_data", PERSONAL_TEXT)
    for pattern, text in _MISSING:
        if pattern.search(question):
            return Refusal("missing_data", text)
    return None
