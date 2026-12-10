"""Periods: the dates a query is bounded by, read from its syntax tree.

The output check needs to know whether the SQL covers the period the
router settled, and the footer needs words for a period the router didn't
give. Both read the query's bounds with sqlglot (it comes with PandasAI),
so a period counts however it is written: ``>=`` and ``<``, ``BETWEEN``,
``EXTRACT(YEAR FROM x) = 2024``, ``DATE_TRUNC('month', x) = ...``, a cast,
a date plus an interval, or a ``generate_series`` of months.

Beam's date columns are timestamps, most with a time of day, so a bound
is read the way Postgres applies it to one: ``x <= '2024-12-31'`` stops
at midnight on 31 December and doesn't cover that day. Only a column cast
to a date (``x::date``, ``DATE(x)``) or truncated takes its last day or
month in whole.
"""

import re

import pandas as pd
import sqlglot
from sqlglot import exp

from slackbot.v2.response import dates

DAY = pd.DateOffset(days=1)
MONTH = pd.DateOffset(months=1)
STEPS = {"YEAR": pd.DateOffset(years=1), "QUARTER": pd.DateOffset(months=3), "MONTH": MONTH, "WEEK": pd.DateOffset(weeks=1), "DAY": DAY}
WRITTEN_DATE = re.compile(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?")
# A time this late is the last moment of its day, as in <= '2024-12-31 23:59:59'.
LAST_MINUTE = pd.Timedelta(hours=23, minutes=59)
FLIPPED = {exp.GTE: exp.LTE, exp.GT: exp.LT, exp.LT: exp.GT, exp.LTE: exp.GTE}
# What reading a query's bounds can raise: SQL that sqlglot can't parse, or a date too far off to hold.
UNREADABLE = (sqlglot.errors.SqlglotError, ValueError, OverflowError)


def _written(node: exp.Expression) -> pd.Timestamp | None:
    """Read a date written out in the SQL: a literal, cast or not, with an interval added or taken off."""
    if isinstance(node, (exp.Cast, exp.Paren, exp.Date, exp.StrToDate)):
        return _written(node.this)
    if isinstance(node, exp.Literal) and node.is_string and WRITTEN_DATE.fullmatch(node.name.strip()):
        try:
            return pd.Timestamp(node.name.strip())
        except ValueError:
            return None
    if isinstance(node, (exp.Add, exp.Sub)) and isinstance(node.expression, exp.Interval):
        start, interval = _written(node.this), node.expression
        step = STEPS.get(interval.text("unit").upper().removesuffix("S"))
        count = interval.this.name if isinstance(interval.this, exp.Literal) else ""
        if start is not None and step is not None and count.isdigit():
            return start + step * int(count) if isinstance(node, exp.Add) else start - step * int(count)
    return None


def _step(column: exp.Expression) -> pd.DateOffset | None:
    """Say what an inclusive bound on this expression takes in: a truncation's unit, a day for a date, None for a timestamp."""
    column = column.unnest()
    as_date = isinstance(column, exp.Date) or (isinstance(column, exp.Cast) and column.to.this == exp.DataType.Type.DATE)
    inner = column.this.unnest() if as_date else column
    if isinstance(inner, (exp.TimestampTrunc, exp.DateTrunc)):
        return STEPS.get(inner.text("unit").upper())
    return DAY if as_date else None


def _compared(kind: type, column: exp.Expression, written: pd.Timestamp, lows: set, highs: set) -> None:
    """Add the bound one comparison sets: ``lows`` are first days, ``highs`` the days after last days."""
    day, step = written.normalize(), _step(column)
    if step is None and kind is not exp.EQ:
        # On a timestamp, >= and > start at the moment written and < and <= stop at it.
        edge = day + DAY if written - day >= LAST_MINUTE else day
        (lows if kind in (exp.GTE, exp.GT) else highs).add(edge)
        return
    step = step or DAY
    if kind in (exp.GTE, exp.EQ):
        lows.add(day)
    if kind is exp.GT:
        lows.add(day + step)
    if kind is exp.LT:
        highs.add(day)
    if kind in (exp.LTE, exp.EQ):
        highs.add(day + step)


def _part(node: exp.Expression) -> tuple[str, int] | None:
    """Read ``EXTRACT(YEAR FROM x) = 2024`` or ``EXTRACT(MONTH FROM x) = 3`` as ("YEAR", 2024) or ("MONTH", 3)."""
    if not isinstance(node, exp.EQ):
        return None
    sides = [side.this if isinstance(side, exp.Cast) else side for side in (node.this.unnest(), node.expression.unnest())]
    extract = next((side for side in sides if isinstance(side, exp.Extract)), None)
    number = next((side for side in sides if isinstance(side, exp.Literal) and side.name.isdigit()), None)
    if extract is None or number is None or extract.name.upper() not in ("YEAR", "MONTH"):
        return None
    return extract.name.upper(), int(number.name)


def _terms(node: exp.Expression) -> list[exp.Expression]:
    """List the conditions joined by AND with this one, itself included."""
    top = node
    while isinstance(top.parent, (exp.And, exp.Paren)):
        top = top.parent
    terms, waiting = [], [top]
    while waiting:
        current = waiting.pop()
        if isinstance(current, (exp.And, exp.Paren)):
            waiting.extend(side for side in (current.this, current.args.get("expression")) if side is not None)
        else:
            terms.append(current)
    return terms


def _calendar_year(node: exp.Expression, lows: set, highs: set) -> None:
    """Add the bounds of ``EXTRACT(YEAR FROM x) = 2024``: the year, or one month of it when a month is given beside it."""
    part = _part(node)
    if part is None or part[0] != "YEAR" or not 1900 <= part[1] <= 2200:
        return
    terms = _terms(node)
    months = [found[1] for found in map(_part, terms) if found and found[0] == "MONTH"]
    # Another EXTRACT beside it (a quarter, a list of months) narrows the year in a way this doesn't read.
    unread = any(_part(term) is None and term.find(exp.Extract) for term in terms)
    if unread or len(months) > 1 or any(not 1 <= month <= 12 for month in months):
        return
    start = pd.Timestamp(year=part[1], month=months[0] if months else 1, day=1)
    lows.add(start)
    highs.add(start + (MONTH if months else STEPS["YEAR"]))


def _step_of(node: exp.Expression | None) -> pd.DateOffset | None:
    """Read a series' step, ``INTERVAL '1 month'`` or ``'1 month'::interval``, as an offset."""
    if isinstance(node, exp.Cast):
        found = re.fullmatch(r"\s*(\d+)\s+([a-z]+?)s?\s*", node.this.name.lower()) if isinstance(node.this, exp.Literal) else None
        count, unit = (found.group(1), found.group(2)) if found else ("", "")
    elif isinstance(node, exp.Interval):
        count, unit = node.this.name if isinstance(node.this, exp.Literal) else "", node.text("unit").lower().removesuffix("s")
    else:
        return None
    step = STEPS.get(unit.upper())
    return step * int(count) if step is not None and count.isdigit() else None


def _series(node: exp.Expression, lows: set, highs: set) -> None:
    """Add the bounds of ``generate_series(first, last, step)``: from its first value to a step past its last."""
    first, last, step = _written(node.args["start"]), _written(node.args["end"]), _step_of(node.args.get("step"))
    if first is not None and last is not None and step is not None:
        lows.add(first.normalize())
        highs.add(last.normalize() + step)


def bounds(sql: str) -> tuple[set, set]:
    """Read every date bound in a query.

    Parameters
    ----------
    sql : str
        One or more Postgres statements.

    Returns
    -------
    tuple of (set of pandas.Timestamp, set of pandas.Timestamp)
        The first days the query starts from, and the days after the last
        days it runs to, from all of its conditions together.

    Raises
    ------
    sqlglot.errors.SqlglotError, ValueError, OverflowError
        The SQL can't be read (``UNREADABLE``).
    """
    lows, highs = set(), set()
    for tree in sqlglot.parse(sql, read="postgres"):
        if tree is None:
            continue
        # Months laid out first, as for a rate each month of a year, bound the query by the series itself.
        for node in tree.find_all(exp.GenerateSeries):
            _series(node, lows, highs)
        for node in tree.find_all(exp.GTE, exp.GT, exp.LT, exp.LTE, exp.EQ, exp.Between):
            if isinstance(node, exp.Between):
                first, last = _written(node.args["low"]), _written(node.args["high"])
                if first is not None:
                    _compared(exp.GTE, node.this, first, lows, highs)
                if last is not None:
                    _compared(exp.LTE, node.this, last, lows, highs)
                continue
            kind, column, written = type(node), node.this, _written(node.expression)
            if written is None:
                kind, column, written = FLIPPED.get(kind, kind), node.expression, _written(node.this)
            if written is not None:
                _compared(kind, column, written, lows, highs)
            _calendar_year(node, lows, highs)
    return lows, highs


def covers(sql: str, start: str, end: str = "") -> bool:
    """Tell whether a query is bounded by a period.

    Parameters
    ----------
    sql : str
        The query that produced an answer.
    start : str
        The period's first day, as YYYY-MM-DD.
    end : str
        The day after its last day, as YYYY-MM-DD; empty for an open end.

    Returns
    -------
    bool
        True when the query starts from ``start`` and runs to ``end``,
        however the bounds are written. A side that reaches the edge of
        Beam's data needs no bound. A query that can't be parsed passes if
        it mentions ``start`` at all.
    """
    try:
        lows, highs = bounds(sql)
        first, last = pd.Timestamp(start), pd.Timestamp(end) if end else None
    except UNREADABLE:
        return start in sql
    return (first in lows or first <= dates.DATA_START) and (last is None or last in highs or last > dates.DATA_END)


def _words(low: pd.Timestamp, high: pd.Timestamp) -> str:
    """Write a span of days the way the router writes a period: "2025", "April 2026", "January to June 2025"."""
    if low.day == 1 and high.day == 1:
        last_month = high - MONTH
        if low.month == 1 and high.month == 1:
            return str(low.year) if last_month.year == low.year else f"{low.year} to {last_month.year}"
        if low == last_month:
            return dates.month_text(low)
        first = low.strftime("%B") if low.year == last_month.year else dates.month_text(low)
        return f"{first} to {dates.month_text(last_month)}"
    last_day = high - DAY
    return dates.day_text(low) if low == last_day else f"{dates.day_text(low)} to {dates.day_text(last_day)}"


def described(sql: str | None) -> str:
    """Put a query's bounds in words, for an answer whose period the router didn't give.

    Parameters
    ----------
    sql : str or None
        The query that produced an answer.

    Returns
    -------
    str
        The span from the earliest first day to the latest last day, e.g.
        "2025" or "3 March 2025 to 14 June 2025". Empty when the query has
        no start or no end, or can't be read.
    """
    try:
        lows, highs = bounds(sql) if sql else (set(), set())
    except UNREADABLE:
        return ""
    if not lows or not highs or min(lows) >= max(highs):
        return ""
    return _words(min(lows), max(highs))
