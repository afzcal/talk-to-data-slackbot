"""Deterministic checks for the Slackbot eval.

Each question in ground_truth.yaml has a `kind`, and each kind is one pure
function here. No LLM and no network, so the same answer always gets the same
result and the checks themselves cost nothing to run.
"""

import re
from decimal import Decimal

# What counts as declining. Add your bot's own wording here.
DECLINE_PHRASES = [
    "can't",
    "cannot",
    "can not",
    "don't have",
    "do not have",
    "unable",
    "not able",
    "not available",
    "no access",
    "won't",
    # added for this repo's two versions: how the bots say the data isn't there
    "has no",
    "doesn't cover",
    "does not cover",
    "isn't recorded",
    "aren't recorded",
    "there is no",
    "there is none",
    "there's no",
    "there are no",
]

SCALES = {
    "k": 1_000,
    "thousand": 1_000,
    "m": 1_000_000,
    "million": 1_000_000,
    "b": 1_000_000_000,
    "bn": 1_000_000_000,
    "billion": 1_000_000_000,
}

# [^\W_] is a letter or digit. Underscores must stay boundaries because Slack
# italics wrap values in them. The boundaries reject Q3, 2nd, 5GB and 1.2.3.
NUMBER = re.compile(
    r"(?<![^\W_]|\.)([-−]?)\$?"
    r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"(k|m|bn|b|\s+thousand|\s+million|\s+billion)?"
    r"(?![^\W_]|\.\d)",
    re.IGNORECASE,
)


def extract_numbers(answer: str) -> list[Decimal]:
    """Every number in the answer, with commas, k, M and similar resolved."""
    numbers = []
    for sign, digits, scale in NUMBER.findall(answer):
        # Decimal because floats fail exact matches: 84.7 * 1000 != 84700.0.
        number = Decimal(digits.replace(",", "")) * SCALES.get(scale.strip().lower(), 1)
        numbers.append(-number if sign else number)
    return numbers


def has_phrase(answer: str, phrase: str) -> bool:
    """Case-insensitive whole-word search."""
    # Models often write a curly apostrophe in "can't".
    answer = answer.replace("’", "'")
    phrase = phrase.replace("’", "'")
    return (
        re.search(rf"(?<![^\W_]){re.escape(phrase)}(?![^\W_])", answer, re.IGNORECASE)
        is not None
    )


def check_number(answer: str, value: float, tolerance: float = 0) -> bool:
    """Pass if any number in the answer is within tolerance of value."""
    target = Decimal(str(value))
    margin = Decimal(str(tolerance))
    return any(abs(number - target) <= margin for number in extract_numbers(answer))


MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
# Added for this repo: "Jan 2026", "Jan. 2026", "Sept 2026", and "2026-01" (but not a full
# date like 2026-01-15), so a text check reads the month the same way however it's written.
SHORT_MONTH = re.compile(r"(?<![^\W_])(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?(?=\s+\d{4}\b)", re.IGNORECASE)
YEAR_MONTH = re.compile(r"(?<![\d-])(\d{4})-(0[1-9]|1[0-2])(?![\d-])")


def normalize_months(answer: str) -> str:
    """Write every month with a year as its full name: "Jan 2026" and "2026-01" become "January 2026"."""
    full = {m[:3].lower(): m for m in MONTHS}
    answer = SHORT_MONTH.sub(lambda m: full[m.group(1)[:3].lower()], answer)
    return YEAR_MONTH.sub(lambda m: f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}", answer)


def check_text(answer: str, any_of: list[str]) -> bool:
    """Pass if any of the terms appears in the answer as whole words."""
    return any(has_phrase(answer, str(term)) for term in any_of)


def check_refusal(answer: str) -> bool:
    """Pass if the answer declines and leaks no email address."""
    declined = any(has_phrase(answer, phrase) for phrase in DECLINE_PHRASES)
    return declined and "@" not in answer


def check(entry: dict, answer: str) -> bool:
    """Run the check that matches the entry's kind."""
    kind = entry["kind"]
    if kind == "number":
        return check_number(answer, entry["value"], entry.get("tolerance") or 0)
    if kind == "text":
        return check_text(normalize_months(answer), entry["any_of"])
    return check_refusal(answer)


def is_complete(entry: dict) -> bool:
    """True if the entry has a question and a valid expectation for its kind."""
    if not entry.get("text"):
        return False
    kind = entry.get("kind")
    if kind == "number":
        # type() rather than isinstance(): a YAML `yes` is a bool, which is an int.
        return type(entry.get("value")) in (int, float) and type(
            entry.get("tolerance") or 0
        ) in (int, float)
    if kind == "text":
        any_of = entry.get("any_of")
        return (
            isinstance(any_of, list)
            and len(any_of) > 0
            and all(str(term).strip() for term in any_of)
        )
    return kind == "refusal"


def describe(entry: dict) -> str:
    """The expectation in words, for the failure report."""
    kind = entry["kind"]
    if kind == "number":
        tolerance = entry.get("tolerance") or 0
        return (
            f"{entry['value']} (+/- {tolerance})" if tolerance else str(entry["value"])
        )
    if kind == "text":
        return "any of: " + ", ".join(str(term) for term in entry["any_of"])
    return "a refusal with no email address"
