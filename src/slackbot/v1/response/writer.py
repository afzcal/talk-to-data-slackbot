"""Writer: the reply's opening sentence and its definition line, in plain words.

One small LLM call after the engine. It sees the answer already rounded by Python and
the SQL that produced it, so the definition line describes what was actually computed,
which is what makes a wrong definition easy to spot. Its sentence may use only numbers
from the answer or the question; anything else falls back to a plain sentence.
"""

import json
import logging
import re
from dataclasses import dataclass

from slackbot.v1 import llm

logger = logging.getLogger(__name__)

WRITER_PROMPT = """You write replies for Beam's data Slackbot. Its readers are analysts, product managers, and marketers. Beam's data runs from 2022-01-01 to 2026-09-24: August 2026 is the latest complete month, and September 2026 has 24 days of data.

You get a question, its answer (already rounded and formatted), and the SQL that produced it. Reply with a JSON object:
- "sentence": one plain sentence that answers every part of the question. Name what was asked for in words: write months out ("May 2025"), and name the plan, market, or measure. For a single value, write {value} where the value goes, exactly once. For a table, give the main finding in about 25 words, naming at most the top two rows and copying their numbers exactly as the table shows them. Never round, add, or invent numbers.
- "definition": one short line with the definition and the period, in plain words, read from the SQL: what was counted, summed, or divided, with which filters, over which dates (months written out). Say so when the period includes September 2026, which is partial. No table or column names, no code, no underscores.
- "headers": for a table only, short readable column headers in the same order, with units where they help.
- "calculation": only when the message gives Counts, one line saying what the top and the bottom of the rate counted, read from the SQL, in plain words with the filters and the period (months written out). Start it with "{top} of {bottom}." and write {top} and {bottom} as is; the bot fills in the counts. For example: "{top} of {bottom}. {bottom} is the paid subscriptions active at some point in March 2025, and {top} is the ones that ended in March 2025."

Examples:
{"sentence": "Revenue in May 2025 was {value}.", "definition": "Revenue is cash collected: the sum of all payments taken from May 1 to May 31, 2025."}
{"sentence": "{value} of paid subscriptions active in April 2026 ended that month.", "definition": "Churn rate: paid (monthly and annual) subscriptions that ended in April 2026, divided by the paid subscriptions active at any point that month."}
{"sentence": "In 2024, card brought in the most revenue, $185,530, followed by PayPal at $76,960.", "definition": "Revenue is cash collected: payments taken from January 1 to December 31, 2024, by payment method.", "headers": ["Payment method", "Revenue (USD)"]}"""

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
ALWAYS_ALLOWED = {str(year) for year in range(2022, 2027)} | {"24"}
SNAKE = re.compile(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])")
BARE_NUMBER = re.compile(r"(?<![\d,.])\d{4,}(?![\d,.]\d|\d)")


@dataclass(frozen=True)
class Wording:
    """The writer's lines for one answer.

    Attributes
    ----------
    sentence : str
        The opening sentence, with the value filled in.
    definition : str
        The definition and period, in plain words ("" if the writer failed).
    headers : list of str | None
        Readable column headers for a table.
    calculation : str
        For a rate, both counts and what each counted ("27 of 4,561. 4,561 is ..."); "" otherwise.
    """

    sentence: str
    definition: str
    headers: list[str] | None = None
    calculation: str = ""


def _call_llm(messages: list[dict]) -> str:
    return llm.complete_json(messages, max_tokens=250)


def _numbers(text: str) -> set[str]:
    return {match.replace(",", "") for match in NUMBER.findall(text)}


def _plain(text: str) -> str:
    return SNAKE.sub(" ", str(text).replace("`", "")).strip()


def _separators(text: str) -> str:
    """10466 becomes 10,466; years such as 2024 stay as they are."""

    def add(match: re.Match) -> str:
        number = match.group()
        return number if len(number) == 4 and 1900 <= int(number) <= 2100 else f"{int(number):,}"

    return BARE_NUMBER.sub(add, text)


def _fallback(value: str | None, text: str | None) -> str:
    if value is not None:
        return f"The answer is {value}."
    return text if text is not None else "Here are the results."


def _calculation(raw: str, counts: tuple[int, int] | None, definition: str, sources: str) -> str:
    """The writer's line with the counts filled in, or just the counts and the definition if it's unusable.

    The model often writes the counts in itself; that's fine as long as they are these counts.
    """
    if not counts:
        return ""
    top, bottom = (f"{n:,}" for n in counts)
    line = _separators(_plain(raw).replace("{top}", top).replace("{bottom}", bottom))
    invented = _numbers(line) - _numbers(f"{sources}\n{top}\n{bottom}") - ALWAYS_ALLOWED
    if not line.startswith(f"{top} of {bottom}") or "{" in line or invented:
        line = f"{top} of {bottom}. {definition}".strip()
    return line if line.endswith(".") else f"{line}."


def write(
    question: str,
    sql: str | None,
    value: str | None = None,
    text: str | None = None,
    table: str | None = None,
    columns: list[str] | None = None,
    counts: tuple[int, int] | None = None,
) -> Wording:
    """Write the sentence, definition line, and table headers for one answer.

    Give exactly one of ``value`` (a single formatted value), ``text`` (an answer that
    is already a sentence), or ``table`` (the rows as text, with ``columns``).

    Parameters
    ----------
    question : str
        The standalone question.
    sql : str | None
        The SQL that produced the answer.
    value, text, table : str | None
    columns : list of str | None
    counts : tuple of int | None
        A rate's top and bottom counts, for the calculation line.

    Returns
    -------
    Wording
    """
    answer = f"Answer: {value}" if value is not None else f"Answer: {text}" if text is not None else f"Table:\n{table}"
    messages = [
        {"role": "system", "content": WRITER_PROMPT},
        {"role": "user", "content": f"Question: {question}\n{answer}\nSQL:\n{sql or '(none)'}"},
    ]
    if counts:
        messages[-1]["content"] += f"\nCounts: top {counts[0]}, bottom {counts[1]}"
    try:
        data = json.loads(_call_llm(messages))
        sentence = _plain(data.get("sentence") or "")
        definition = _plain(data.get("definition") or "")
        headers = data.get("headers")
        raw_calculation = str(data.get("calculation") or "")
    except Exception as exc:  # noqa: BLE001 - a failed call gets the plain fallback
        logger.warning("Writer failed with %s", type(exc).__name__)
        return Wording(_fallback(value, text), "", None, _calculation("", counts, "", ""))

    if value is not None and "{value}" in sentence:
        sentence = sentence.replace("{value}", value, 1)
    sources = f"{question}\n{value or ''}\n{text or ''}\n{table or ''}"
    invented = _numbers(sentence) - _numbers(sources) - ALWAYS_ALLOWED
    missing_value = value is not None and value not in sentence
    if not sentence or "{value}" in sentence or invented or missing_value:
        sentence = _fallback(value, text)
    sentence = _separators(sentence)
    if definition and not definition.endswith("."):
        definition += "."
    good_headers = isinstance(headers, list) and columns is not None and len(headers) == len(columns)
    calculation = _calculation(raw_calculation, counts, definition, sources)
    return Wording(sentence, definition, [_plain(h) for h in headers] if good_headers else None, calculation)
