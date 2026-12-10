"""The calculation line under a rate: what its top and bottom counted, in plain words.

A one-row answer whose main value is a rate, with the two counts behind it
beside it, gets a line such as "11 of 1,772. 1,772 is the paid
subscriptions ... active at some point in July 2026, and 11 is the ones
that ended in July 2026." One LLM call writes the two descriptions from
the query that ran, never from the question, so a wrong count shows on
its face. A description that fails the guard gives way to the counts'
column names.
"""

import json
import logging
import math
from collections.abc import Callable

from slackbot.v2 import llm
from slackbot.v2.response.formatter import Shown
from slackbot.v2.response.sentence import CODE_STYLE, _numbers

logger = logging.getLogger(__name__)

MAX_TOKENS = 150
TIMEOUT_SECONDS = 10
MAX_CHARS = 220

SYSTEM_PROMPT = """\
You read one SQL query and say, in plain words, what two of its result columns count. Reply with one JSON object: \
{"bottom": ..., "top": ...}. "bottom" describes the bottom column as a noun phrase, e.g. "the paid subscriptions of \
users who signed up in 2024 that were active at some point in July 2026". "top" describes the top column, e.g. \
"the ones that ended in July 2026". Read only the query: its tables, joins, conditions, and date bounds, exactly as \
written, even if they look wrong. Write months and years out ("July 2026", "2025"), never days or SQL dates. No \
column or table names, no SQL, no numbers other than years."""


def _counts(shown: Shown) -> tuple[int, int] | None:
    """Find, in a one-row rate, the two whole-number columns whose ratio is the rate: (top, bottom)."""
    if len(shown.rows) != 1 or shown.main < 0 or shown.frame is None or shown.columns[shown.main].unit != "percent":
        return None
    row = shown.frame.iloc[0]
    rate = float(row.iloc[shown.main])
    whole = [
        i
        for i, column in enumerate(shown.columns)
        if i != shown.main and column.numeric and float(row.iloc[i]).is_integer()
    ]
    for top in whole:
        for bottom in whole:
            if top != bottom and row.iloc[bottom] > 0 and math.isclose(row.iloc[top] / row.iloc[bottom], rate, rel_tol=1e-3):
                return top, bottom
    return None


def _usable(text, sql: str) -> bool:
    return (
        isinstance(text, str)
        and 0 < len(text.strip()) <= MAX_CHARS
        and not CODE_STYLE.search(text)
        and not _numbers(text) - _numbers(sql)
    )


def write(sql: str | None, shown: Shown, complete: Callable[[list[dict]], tuple[str, int]] | None = None) -> str:
    """Write the calculation line for a rate, or "" for any other answer.

    Parameters
    ----------
    sql : str or None
        The query that ran.
    shown : Shown
        The result as the formatter laid it out.
    complete : callable, optional
        Sends chat messages to the LLM and returns its text and tokens;
        LiteLLM by default, a fake in tests.

    Returns
    -------
    str
        "N of M. M is ..., and N is ...", or "N of M: <top column> out of
        <bottom column>." when the descriptions can't be used.
    """
    found = _counts(shown) if sql else None
    if found is None:
        return ""
    top, bottom = found
    n, m = shown.rows[0][top], shown.rows[0][bottom]
    columns = shown.frame.columns
    given = json.dumps({"sql": sql, "top_column": str(columns[top]), "bottom_column": str(columns[bottom])})
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": given}]
    try:
        text, _ = (complete or _complete)(messages)
        data = json.loads(text)
        said = [" ".join(str(data.get(key, "")).split()).rstrip(".") for key in ("bottom", "top")]
        if all(_usable(part, sql) for part in said):
            return f"{n} of {m}. {m} is {said[0]}, and {n} is {said[1]}."
        logger.warning("Dropped the model's calculation line: it didn't pass the guard.")
    except Exception as exc:  # noqa: BLE001 - the answer goes out with the plain line instead
        logger.warning("Calculation line call failed: %s", type(exc).__name__)
    return f"{n} of {m}: {shown.columns[top].header.lower()} out of {shown.columns[bottom].header.lower()}."


def _complete(messages: list[dict]) -> tuple[str, int]:
    return llm.complete(messages, max_tokens=MAX_TOKENS, timeout=TIMEOUT_SECONDS, json_mode=True)
