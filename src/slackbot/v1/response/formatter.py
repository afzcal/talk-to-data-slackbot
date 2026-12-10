"""Formatter: turn the engine's result into the reply posted in Slack.

Every answer reads the same way: one plain sentence that answers the question with the
value and its unit, then (for several rows) the table, list, or chart, then one line
with the definition and period. The SQL returns raw values and ratios; rounding and
percentages happen here, by the unit the router gave. The sentence, definition, and
headers come from the writer; the output checks run first.
"""

import calendar
import numbers
import re
from dataclasses import dataclass
from itertools import permutations

import pandas as pd

from slackbot.contract import BotReply
from slackbot.v1.analysis_engine.engine import EngineResult
from slackbot.v1.orchestration.router import Decision
from slackbot.v1.response.charts import (
    DATA_END,
    PARTIAL_YEAR,
    ChartError,
    _pretty,
    axis_label,
    draw_chart,
    drop_after_data,
    is_year_number,
    is_yearly,
    partial_year,
    split_partial_month,
)
from slackbot.v1.response.checks import check, fallback_definition
from slackbot.v1.response.writer import Wording, write

CHART_TEXT = "Here's the chart."
MAX_ROWS = 20
RATIO_NAME = re.compile(r"rate|share|ratio|pct|percent|conversion|churn", re.IGNORECASE)
MONTH_COLUMN = re.compile(r"(^|_)month($|_)", re.IGNORECASE)
TIMES_100 = re.compile(r"\*\s*100(\.0*)?\b|\b100(\.0*)?\s*\*")
PARTIAL_DAYS = f"September 2026 has {DATA_END.day} days of data so far."
PARTIAL_NOTE = f"Through August 2026, the last complete month. {PARTIAL_DAYS[:-1]}, so it isn't plotted."


@dataclass(frozen=True)
class Formatted:
    """The reply, and the writer's lines behind it (kept so the answer can be reshaped)."""

    reply: BotReply
    wording: Wording | None


def format_number(value: numbers.Number) -> str:
    """Whole numbers with thousands separators; others with 2 decimals, or 4 below 1."""
    value = float(value)
    if value.is_integer():
        return f"{int(value):,}"
    if abs(value) < 1:
        return f"{value:.4f}"
    return f"{value:,.2f}"


def format_value(value: numbers.Number, unit: str, already_percent: bool = False) -> str:
    """Round and label one number by its unit.

    Parameters
    ----------
    value : number
    unit : {"count", "usd", "percent", "minutes", "none"}
    already_percent : bool
        The value was multiplied by 100 before it got here.

    Returns
    -------
    str
    """
    value = float(value)
    if unit == "percent":
        return f"{value if already_percent or abs(value) > 1 else value * 100:.2f}%"
    if unit == "usd":
        amount = f"{abs(value):,.0f}" if value.is_integer() else f"{abs(value):,.2f}"
        return f"-${amount}" if value < 0 else f"${amount}"
    if unit == "minutes":
        return f"{value:,.1f} minutes"
    if unit == "count":
        return f"{round(value):,}"
    return format_number(value)


def _date(value: pd.Timestamp, monthly: bool) -> str:
    if pd.isna(value):
        return ""
    return f"{value:%B %Y}" if monthly else f"{value:%B} {value.day}, {value.year}"


def _month_number(values: pd.Series, name) -> bool:
    """A numeric column of months 1 to 12, as ``EXTRACT(MONTH ...)`` returns."""
    if not MONTH_COLUMN.search(str(name)) or pd.api.types.is_bool_dtype(values):
        return False
    if not pd.api.types.is_numeric_dtype(values) or values.empty or values.isna().any():
        return False
    return bool((values % 1 == 0).all() and values.between(1, 12).all())


def _cells(values: pd.Series, name: str, unit: str) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(values):
        if is_yearly(values):
            return values.map(lambda v: "" if pd.isna(v) else str(v.year))
        monthly = bool((values.dropna().dt.day == 1).all() and (values.dropna().dt.hour == 0).all())
        return values.map(lambda v: _date(v, monthly))
    if is_year_number(values, name):
        return values.map(lambda v: str(int(v)))
    if _month_number(values, name):
        return values.map(lambda v: calendar.month_name[int(v)])
    if pd.api.types.is_bool_dtype(values) or not pd.api.types.is_numeric_dtype(values):
        return values.astype(str)
    if RATIO_NAME.search(str(name)) and values.abs().max() <= 1:
        return values.map(lambda v: "" if pd.isna(v) else f"{v * 100:.2f}%")
    cell_unit = unit if unit in ("usd", "minutes") else "none"
    if cell_unit == "minutes":
        return values.map(lambda v: "" if pd.isna(v) else f"{v:,.1f}")
    return values.map(lambda v: "" if pd.isna(v) else format_value(v, cell_unit))


def _display(df: pd.DataFrame, unit: str) -> pd.DataFrame:
    """The rows as strings: months written out, rates as percentages, separators everywhere."""
    shown = df.head(MAX_ROWS).copy()
    for column in shown.columns:
        shown[column] = _cells(shown[column], column, unit)
    return shown


def _headers(df: pd.DataFrame, wording: Wording, unit: str) -> list[str]:
    if wording.headers and len(wording.headers) == len(df.columns):
        return wording.headers
    return [axis_label(c, unit) if unit == "minutes" and _is_amount(df[c], c) else _pretty(c) for c in df.columns]


def _is_amount(values: pd.Series, name) -> bool:
    return pd.api.types.is_numeric_dtype(values) and not is_year_number(values, name) and not _month_number(values, name)


def _ranked(df: pd.DataFrame) -> pd.DataFrame:
    """A breakdown by category (one label column, one number column), largest first."""
    if len(df.columns) != 2 or not pd.api.types.is_numeric_dtype(df.iloc[:, 1]):
        return df
    labels = df.iloc[:, 0]
    if pd.api.types.is_numeric_dtype(labels) or pd.api.types.is_datetime64_any_dtype(labels):
        return df
    return df.sort_values(df.columns[1], ascending=False, kind="stable").reset_index(drop=True)


def _grid(shown: pd.DataFrame, headers: list[str]) -> str:
    """Columns padded to line up: text on the left, numbers on the right."""
    columns = [[str(h), *shown.iloc[:, i].astype(str)] for i, h in enumerate(headers)]
    widths = [max(len(cell) for cell in column) for column in columns]
    left = [i == 0 or not shown.iloc[:, i].astype(str).str.match(r"^-?[$\d]").all() for i in range(len(headers))]
    lines = []
    for row in zip(*columns):
        cells = [c.ljust(w) if lft else c.rjust(w) for c, w, lft in zip(row, widths, left)]
        lines.append("  ".join(cells).rstrip())
    return "\n".join(lines)


def _table(shown: pd.DataFrame, headers: list[str], total_rows: int) -> str:
    text = f"```\n{_grid(shown, headers)}\n```"
    if total_rows > MAX_ROWS:
        text += f"\n(first {MAX_ROWS} of {total_rows} rows)"
    return text


def _bullets(shown: pd.DataFrame, headers: list[str]) -> str:
    lines = []
    for row in shown.itertuples(index=False):
        first, rest = row[0], list(zip(headers[1:], row[1:]))
        if len(rest) == 1:
            lines.append(f"• {first}: {rest[0][1]}")
        else:
            lines.append(f"• {first}: " + ", ".join(f"{h} {v}" for h, v in rest))
    return "\n".join(lines)


def rate_counts(result: EngineResult, unit: str, shown: str) -> tuple[int, int] | None:
    """A single rate's top and bottom counts, from the row its last query returned, or None.

    The counts must give the answer's rate as shown (``shown``, to its rounding): columns
    named numerator and denominator first, otherwise the one pair of whole-number columns
    that does. Several pairs that fit (as any count over zero does for a 0% rate) give None.
    """
    rows = result.rows
    if unit != "percent" or result.kind != "number" or not isinstance(rows, pd.DataFrame) or len(rows) != 1:
        return None
    counts = {}
    for column in rows.columns:
        try:
            number = float(rows[column].iloc[0])
        except (TypeError, ValueError):
            continue
        if not pd.api.types.is_bool_dtype(rows[column]) and number >= 0 and number.is_integer():
            counts[str(column).lower()] = int(number)

    def fits(top: int, bottom: int) -> bool:
        return 0 < bottom and top <= bottom and format_value(top / bottom, "percent") == shown

    if "numerator" in counts and "denominator" in counts:
        pair = counts["numerator"], counts["denominator"]
        return pair if fits(*pair) else None
    pairs = {(top, bottom) for (_, top), (_, bottom) in permutations(counts.items(), 2) if fits(top, bottom)}
    return pairs.pop() if len(pairs) == 1 else None


def _period_note(decision: Decision) -> str | None:
    if not decision.assumed_period:
        return None
    latest = ", the latest complete month" if decision.assumed_period == "August 2026" else ""
    return f"No period given, so I used {decision.assumed_period}{latest}."


def format_reply(
    result: EngineResult,
    decision: Decision | None = None,
    wording: Wording | None = None,
    shape: str | None = None,
) -> Formatted:
    """Build the reply for one engine result.

    Parameters
    ----------
    result : EngineResult
    decision : Decision | None
        The router's decision: the question, unit, output, chart title, and any assumed period.
    wording : Wording | None
        The writer's lines from before, to reshape an answer without another LLM call.
    shape : {"table", "list", "chart"} | None
        How to show several rows; defaults to the router's output.

    Returns
    -------
    Formatted
    """
    problem = check(result)
    if problem is not None:
        return Formatted(BotReply(text=problem.text, route=problem.route, sql=result.sql, chart_path=None), None)
    decision = decision or Decision("answer", "")
    unit = decision.unit
    shape = shape or ("chart" if decision.output == "chart" else "table")
    notes: list[str] = []
    chart_path = None

    if result.kind == "number":
        scaled = bool(TIMES_100.search(f"{result.sql or ''}\n{result.code or ''}"))
        value = format_value(result.value, unit, already_percent=scaled)
        wording = wording or write(decision.question, result.sql, value=value, counts=rate_counts(result, unit, value))
        body = wording.sentence
    elif result.kind == "string":
        wording = wording or write(decision.question, result.sql, text=str(result.value))
        body = wording.sentence
    elif result.kind == "chart":
        wording = wording or Wording(CHART_TEXT, "")
        body, chart_path = wording.sentence, result.chart_path
    else:
        df = _ranked(drop_after_data(result.value))
        plotted, had_partial = split_partial_month(df)
        if shape == "chart":
            try:
                chart_path = draw_chart(plotted, decision.title or decision.question, unit)
                if len(plotted) < len(df):
                    df, had_partial = plotted, False
                    notes.append(PARTIAL_NOTE)
            except ChartError:
                chart_path = None
        if had_partial:
            notes.append(PARTIAL_DAYS)
        if partial_year(df):
            notes.append(PARTIAL_YEAR)
        shown = _display(df, unit)
        wording = wording or write(
            decision.question, result.sql, table=shown.to_string(index=False), columns=[str(c) for c in df.columns]
        )
        headers = _headers(df, wording, unit)
        rows = _bullets(shown, headers) if shape == "list" else _table(shown, headers, len(df))
        body = f"{wording.sentence}\n{rows}"

    definition = wording.definition or fallback_definition(result.sql)
    last = wording.calculation or definition
    if wording.calculation and not wording.definition:
        last = f"{wording.calculation} {definition}"
    lines = [body, f"_{last}_"]
    lines += [note for note in (_period_note(decision), *notes) if note]
    return Formatted(BotReply(text="\n".join(lines), route="answer", sql=result.sql, chart_path=chart_path), wording)
