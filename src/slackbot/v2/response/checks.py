"""Output checks: what must hold before a result is shown.

The result isn't empty, a rate or share is a ratio between 0 and 1, the
SQL covers the period the router settled, and no ID or contact column
comes back. A failed check sends the question to the engine once more
with the reason fed back; a second failure becomes a failure reply.
"""

import math
import numbers
import re
from dataclasses import dataclass

import pandas as pd

from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.response import periods

PERSONAL_COLUMN = re.compile(r"(^|_)ids?$|e_?mail|phone|password|address", re.IGNORECASE)
RATIO_NAME = re.compile(r"rate|share|pct|percent|ratio|conversion", re.IGNORECASE)


@dataclass(frozen=True)
class Check:
    """One check's outcome.

    Attributes
    ----------
    name : str
        not_empty, rate_range, period, or no_personal_columns.
    ok : bool
        Whether it passed.
    detail : str
        For a failure, what was wrong and how to fix it, written for the engine's retry.
    """

    name: str
    ok: bool
    detail: str = ""


def _is_number(value) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _missing(value) -> bool:
    return value is None or (_is_number(value) and math.isnan(value))


def _numeric_columns(frame: pd.DataFrame) -> list[str]:
    return [
        column
        for column in frame.columns
        if pd.api.types.is_numeric_dtype(frame[column]) and not pd.api.types.is_bool_dtype(frame[column])
    ]


def _not_empty(result: EngineResult) -> Check:
    value = result.value
    if result.kind == "dataframe":
        numeric = _numeric_columns(value)
        empty = value.empty or (
            len(value) == 1 and (value.iloc[0].isna().all() or (bool(numeric) and pd.isna(value[numeric[0]].iloc[0])))
        )
    elif result.kind == "string":
        empty = not str(value or "").strip()
    else:
        empty = _missing(value)
    return Check("not_empty", not empty, "The query returned nothing. Check the filters and the period's bounds." if empty else "")


def _whole(values) -> bool:
    return all(float(v).is_integer() for v in values)


def _rates(result: EngineResult) -> list[float]:
    """Return the values that should be rates: columns named like one, or a lone column of fractions.

    Whole numbers in a column that isn't named like a rate are counts, even
    when the router guessed the unit was percent.
    """
    if result.kind == "number" and _is_number(result.value):
        return [] if _whole([result.value]) else [float(result.value)]
    if result.kind != "dataframe":
        return []
    numeric = _numeric_columns(result.value)
    columns = [column for column in numeric if RATIO_NAME.search(str(column))]
    if not columns and len(numeric) == 1 and not _whole(result.value[numeric[0]].dropna()):
        columns = numeric
    return [float(v) for column in columns for v in result.value[column].dropna()]


def _rate_range(result: EngineResult, decision: Decision) -> Check:
    bad = [v for v in _rates(result) if not 0 <= v <= 1] if decision.unit == "percent" else []
    detail = (
        f"A rate or share came back as {bad[0]:g}, outside 0 to 1. Return it as a ratio between 0 and 1, "
        "not multiplied by 100."
        if bad
        else ""
    )
    return Check("rate_range", not bad, detail)


def _period(result: EngineResult, decision: Decision) -> Check:
    start = decision.period_start
    ok = not start or not result.sql or periods.covers(result.sql, start, decision.period_end)
    end = f" and before '{decision.period_end}'" if decision.period_end else ""
    detail = "" if ok else f"The SQL doesn't cover the period asked for. Bound it from '{start}'{end}."
    return Check("period", ok, detail)


def _no_personal_columns(result: EngineResult) -> Check:
    columns = [str(c) for c in result.value.columns] if result.kind == "dataframe" else []
    bad = [column for column in columns if PERSONAL_COLUMN.search(column)]
    detail = f"The result has the column(s) {', '.join(bad)}. Return totals and counts only, never ID or contact columns." if bad else ""
    return Check("no_personal_columns", not bad, detail)


def run(result: EngineResult, decision: Decision) -> list[Check]:
    """Check one engine result against the router's terms.

    Parameters
    ----------
    result : EngineResult
        A number, string, DataFrame, or chart (not an error).
    decision : Decision
        The router's terms: the unit and the period's bounds.

    Returns
    -------
    list of Check
        All four checks, in order, passed or not.
    """
    return [_not_empty(result), _rate_range(result, decision), _period(result, decision), _no_personal_columns(result)]


def feedback(outcome: list[Check]) -> str:
    """Return the failed checks' details, one per line, for the engine's retry; empty when all passed."""
    return "\n".join(check.detail for check in outcome if not check.ok)
