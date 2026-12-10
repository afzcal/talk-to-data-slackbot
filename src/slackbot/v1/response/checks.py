"""Output Checks: catch an error, an empty answer, or user-level rows before a reply goes out.

The engine already retried once (after an error or an empty answer), so here a failure
is said plainly. Every answer must state its definition and period; when the writer
couldn't give one, ``fallback_definition`` reads the period from the SQL.
"""

import os
import re
from dataclasses import dataclass

import pandas as pd

from slackbot.contract import Route
from slackbot.v1.analysis_engine.engine import EngineResult, is_empty
from slackbot.v1.intake.guardrails import PERSONAL_TEXT

ERROR_TEXT = (
    "Sorry, I couldn't answer that. Try rewording the question, for example with the measure and the month, "
    "like \"What was our revenue in August 2026?\""
)
EMPTY_TEXT = (
    "I didn't find any data for that. The data runs from January 2022 to September 24, 2026; "
    "try another period or a broader question."
)
ID_COLUMN = re.compile(r"(^|_)id$", re.IGNORECASE)
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASS", re.IGNORECASE)
SECRET_SETTINGS = ("DB_USER", "DB_HOST")
MIN_SECRET = 8  # shorter values under such names are flags like "false", not secrets
MIN_SETTING = 4
SQL_DATE = re.compile(r"'(\d{4}-\d{2}-\d{2})")


@dataclass(frozen=True)
class Problem:
    """A reply to send instead of the answer."""

    route: Route
    text: str


def check(result: EngineResult) -> Problem | None:
    """Return the problem with a result, or None if it can go out.

    Parameters
    ----------
    result : EngineResult

    Returns
    -------
    Problem | None
    """
    if result.kind == "error":
        return Problem("error", ERROR_TEXT)
    if result.kind != "chart" and is_empty(result.value):
        return Problem("error", EMPTY_TEXT)
    if result.kind == "dataframe" and any(ID_COLUMN.search(str(column)) for column in result.value.columns):
        return Problem("refuse", PERSONAL_TEXT)
    return None


def _day(timestamp: pd.Timestamp) -> str:
    return f"{timestamp:%B} {timestamp.day}, {timestamp.year}"


def fallback_definition(sql: str | None) -> str:
    """A period line read from the SQL's dates, for when the writer gave no definition."""
    dates = sorted(pd.Timestamp(d) for d in SQL_DATE.findall(sql or ""))
    note = "Ask me for the SQL to see exactly what was counted."
    if len(dates) < 2:
        return f"Period: all the data, January 1, 2022 to September 24, 2026. {note}"
    start, end = dates[0], dates[-1]
    if end.day == 1:
        end -= pd.Timedelta(days=1)
    return f"Period: {_day(start)} to {_day(end)}. {note}"


def _secret_values() -> list[str]:
    """The values of the environment's secrets: names with KEY, TOKEN, SECRET, or PASS, plus DB_USER and DB_HOST."""
    return [
        value for name, value in os.environ.items()
        if (name.upper() in SECRET_SETTINGS and len(value) >= MIN_SETTING)
        or (SECRET_NAME.search(name) and len(value) >= MIN_SECRET)
    ]


def leaks_secret(*texts: str | None) -> bool:
    """True if any of the texts (a reply, its SQL) holds the value of a secret setting.

    Model-written code can reach the environment by paths the code check misses, so the
    final reply is checked too. Never logs or returns the value itself.
    """
    secrets = _secret_values()
    return any(secret in text for text in texts if text for secret in secrets)
