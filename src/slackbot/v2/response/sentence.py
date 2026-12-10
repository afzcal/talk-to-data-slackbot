"""The opening sentence of an answer: one plain sentence that answers every part of the question.

One LLM call writes it from the question, the router's terms, and the
values as the formatter already wrote them, so it formats nothing itself.
The sentence is kept only if every number in it appears in what the model
was given and it has no code-style names. Otherwise a plain sentence built
from the terms takes its place, which still names what was asked.
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from slackbot.v2 import llm
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.response import dates
from slackbot.v2.response.formatter import Shown, strip_links

logger = logging.getLogger(__name__)

MAX_TOKENS = 120
TIMEOUT_SECONDS = 10
MAX_CHARS = 400
MAX_FACT_ROWS = 60
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
CODE_STYLE = re.compile(r"[A-Za-z0-9]_[A-Za-z0-9]|`|\bSELECT\b")
SHOWN_AS = {
    "plain": "this sentence alone",
    "table": "a table, after the sentence",
    "list": "a list, after the sentence",
    "chart": "a chart with a table of its numbers, after the sentence",
}

SYSTEM_PROMPT = """\
You write the opening sentence of a Slack answer about Beam's data (Beam is a streaming company). You get the \
question, what was measured and for which period, and the result with every value already formatted. Reply with \
the sentence only.

Rules:
- One plain sentence that answers every part of the question; add a second short sentence only if the question \
has several parts.
- Name what was asked for in words: the measure, and any plan, market, device, payment method, or other group. \
Write months out in full with the year ("May 2025").
- Copy values exactly as they appear in the result, with their units and separators ("$52,700", "4.02%", "6,014 \
users"), and say what a count counts. Use no number that isn't in the input; do no arithmetic and no rounding.
- For a "which" question, name the answer first, then its value.
- When the result has several rows, say what they show and name the highest row or the overall pattern; don't \
list every row, because they follow your sentence.
- Don't define or explain the measure, and don't repeat the "note": the definition and the note follow your \
sentence.
- Plain words only: no code-style names such as churn_rate, no column names, no SQL, no markdown, no links.
- At most 45 words.

Examples:
Revenue in May 2025 was $52,700.
There are 57 months of data, from January 2022 to September 2026.
The monthly churn rate for paid plans in April 2026 was 4.02%: 322 of the 8,013 paid subscriptions active that \
month ended."""


@dataclass(frozen=True)
class Opening:
    """An answer's opening sentence.

    Attributes
    ----------
    text : str
        The sentence.
    tokens : int
        Tokens the LLM call used.
    written_by : str
        "llm", "fallback" (the plain sentence built from the terms), or
        "engine" (a text answer passed through).
    """

    text: str
    tokens: int = 0
    written_by: str = "llm"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def fallback(question: str, decision: Decision, shown: Shown) -> str:
    """Build a plain opening sentence without an LLM; it names what was asked and gives the main value."""
    label = decision.label or decision.metric.replace("_", " ")
    period = f", {decision.period}" if decision.period else ""
    asked = "" if label else f"You asked: “{question}” "
    if shown.chart_path and not shown.rows:
        return f"Here's the chart: {decision.chart_title or label or question}."
    if not shown.rows:
        return f"{asked}{_capital(label)}{period}: no rows came back.".strip()
    main = max(shown.main, 0)
    if len(shown.rows) == 1:
        row = shown.rows[0]
        others = [f"{c.header.lower()} {cell}" for i, (c, cell) in enumerate(zip(shown.columns, row, strict=True)) if i != main]
        name = label or shown.columns[main].header.lower()
        return f"{asked}{_capital(name)}{period}: {row[main]}{' (' + ', '.join(others) + ')' if others else ''}."
    group = shown.columns[0].header.lower()
    what = f"{label} by {group}" if label else f"by {group}"
    high = shown.highlights().get("highest")
    lead = f": {high[0]} is highest at {high[1]}." if high else "."
    return f"{asked}{_capital(what)}{period}{lead}"


def _facts(question: str, decision: Decision, shown: Shown) -> dict:
    result = {"columns": [c.header for c in shown.columns], "rows": shown.rows[:MAX_FACT_ROWS], "total_rows": len(shown.rows)}
    facts = {
        "question": question,
        "measure": decision.label,
        "period": decision.period,
        "filters": list(decision.filters),
        "result": result | shown.highlights(),
        "shown_as": SHOWN_AS.get(shown.layout, ""),
        "note": shown.note,
    }
    return {key: value for key, value in facts.items() if value}


def _numbers(text: str) -> set[str]:
    return {match.replace(",", "") for match in NUMBER.findall(text)}


def problem(sentence: str, given: str) -> str | None:
    """Say why a model-written sentence can't be used, or None when it can.

    Parameters
    ----------
    sentence : str
        What the model wrote.
    given : str
        Everything the model was given, as text.
    """
    if not sentence.strip():
        return "it's empty"
    if len(sentence) > MAX_CHARS:
        return "it's too long"
    if CODE_STYLE.search(sentence):
        return "it has a code-style name"
    made_up = _numbers(sentence) - _numbers(given) - _numbers(dates.DATA_END_TEXT)
    if made_up:
        return f"it has a number that wasn't in the result ({min(made_up)})"
    return None


def write(
    question: str,
    decision: Decision,
    shown: Shown,
    complete: Callable[[list[dict]], tuple[str, int]] | None = None,
) -> Opening:
    """Write the opening sentence for a result.

    Parameters
    ----------
    question : str
        The standalone question.
    decision : Decision
        The router's terms: label, definition, period, and filters.
    shown : Shown
        The result as the formatter laid it out.
    complete : callable, optional
        Sends chat messages to the LLM and returns its text and tokens;
        LiteLLM by default, a fake in tests.

    Returns
    -------
    Opening
        The model's sentence when it passes the guard, the plain fallback
        when the call fails or the sentence doesn't, and a text answer
        from the engine as it is.
    """
    if shown.text:
        return Opening(shown.text, written_by="engine")
    if not shown.rows:
        return Opening(fallback(question, decision, shown), written_by="fallback")
    given = json.dumps(_facts(question, decision, shown), ensure_ascii=False)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": given}]
    tokens = 0
    try:
        if complete is None:
            text, tokens = llm.complete(messages, max_tokens=MAX_TOKENS, timeout=TIMEOUT_SECONDS)
        else:
            text, tokens = complete(messages)
        text = " ".join(strip_links(text or "").strip().strip('"').split())
        why = problem(text, f"{given} {decision.definition}")
        if why is None:
            return Opening(text, tokens)
        logger.warning("Dropped the model's opening sentence: %s.", why)
    except Exception as exc:  # noqa: BLE001 - the answer goes out with the plain sentence instead
        logger.warning("Opening sentence call failed: %s", type(exc).__name__)
    return Opening(fallback(question, decision, shown), tokens, written_by="fallback")
