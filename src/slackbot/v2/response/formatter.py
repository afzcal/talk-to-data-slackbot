"""Formatter: turn the engine's result into the reply posted in Slack.

The engine returns raw values and ratios; rounding, percentages, dollars,
readable headers, and month names happen here. ``present`` lays a result
out for reading, and ``compose`` writes the reply around it: the opening
sentence, then a table, a list, or a chart with its numbers, then the
footer with the definition, period, data date, and source. Links never
leave the bot, and a failure says whether a limit or an outage was hit.
"""

import logging
import numbers
import re
from dataclasses import dataclass, field

import pandas as pd

from slackbot.contract import BotReply
from slackbot.v2.analysis_engine.engine import EngineResult
from slackbot.v2.orchestration.router import Decision
from slackbot.v2.response import dates, periods
from slackbot.v2.response.checks import Check

logger = logging.getLogger(__name__)

MAX_ROWS = 20
LAYOUTS = ("plain", "table", "list", "chart")
RATIO_NAME = re.compile(r"rate|share|pct|percent|ratio|conversion", re.IGNORECASE)
USD_NAME = re.compile(r"usd|revenue|amount|price|dollar|arpu|mrr", re.IGNORECASE)
MINUTES_NAME = re.compile(r"minute|duration", re.IGNORECASE)
HEADERS = {"country": "Market", "method": "Payment method", "device_type": "Device type"}
UPPERCASE = {"usd": "USD", "mau": "MAU", "dau": "DAU", "arpu": "ARPU", "mrr": "MRR", "eu": "EU", "us": "US", "id": "ID"}
VALUE_NAMES = {"paypal": "PayPal", "ios": "iOS"}
LINK = re.compile(r"<(?:https?://|mailto:|www\.)[^>|]*(?:\|([^>]*))?>|(?:https?://|www\.)\S+", re.IGNORECASE)
SLACK_PING = re.compile(r"<[!@#][^>]*>")
MISSING = "n/a"

LIMIT_TEXT = (
    "I couldn't finish that one because I hit a limit: the query ran past my 15-second cap, or too many requests "
    "arrived at once, so I stopped. You could:\n"
    "• Ask about a shorter period, such as one month or one year.\n"
    "• Ask for one total instead of a breakdown.\n"
    "• Ask again in a minute."
)
OUTAGE_TEXT = (
    "I couldn't answer because of an outage on my side: the database or the language model isn't responding. "
    "Your question is fine. You could:\n"
    "• Ask again in a few minutes.\n"
    "• If it keeps happening, tell the bot's owner what time you asked, so they can find it in the log."
)
PROBLEM_TEXT = (
    "I couldn't get a reliable answer to that one, even on a second try. It wasn't a limit or an outage: the query "
    "I wrote didn't work. You could:\n"
    "• Rephrase it, naming the measure and the period, for example “What was revenue in August 2026?”\n"
    "• Ask about one thing at a time.\n"
    "• Ask “What can you do?” to see what I cover."
)
CHECK_TEXT = (
    "I got a result but I'm not showing it, because {reasons}. It wasn't a limit or an outage. You could:\n"
    "• Rephrase it, naming the measure and the period, for example “What was revenue in August 2026?”\n"
    "• Ask about one thing at a time.\n"
    "• Ask “What can you do?” to see what I cover."
)
CHECK_REASONS = {
    "not_empty": "it came back empty",
    "rate_range": "a rate came out below 0% or above 100%",
    "period": "the query didn't cover the period you asked about",
    "no_personal_columns": "it included ID or contact columns, which I don't share",
}
NONE_FOUND_TEXT = "None found: the query came back empty."
SECRET_REASON = "it held one of my own keys or logins, which I never share"
LIMIT_ERRORS = re.compile(r"statement timeout|QueryCanceled|EngineTimeout|RateLimit|rate limit|ContextWindow", re.IGNORECASE)
OUTAGE_ERRORS = re.compile(
    r"OperationalError|InterfaceError|could not connect|connection (?:refused|reset|timed out)|connection to server"
    r"|APIConnectionError|ServiceUnavailable|InternalServerError|AuthenticationError|APIError|BadGateway|Timeout"
    r"|EngineDied|PoolError",
    re.IGNORECASE,
)
NOTHING_TO_PLOT_TEXT = "There's only one value here, so there's nothing to plot. I can show it as a table or a list instead."


def format_value(value: float, unit: str) -> str:
    """Write one number for Slack.

    Parameters
    ----------
    value : float
        A raw value; rates and shares as ratios between 0 and 1.
    unit : str
        percent, usd, count, minutes, or other.

    Returns
    -------
    str
        e.g. "4.02%", "$91,632", "6,014", "12.3 minutes".
    """
    value = float(value)
    if unit == "percent":
        return f"{value * 100:.2f}%" if abs(value) <= 1 else f"{value:.2f}%"
    if unit == "usd":
        return f"${value:,.0f}" if value.is_integer() else f"${value:,.2f}"
    if unit == "count":
        return f"{int(value):,}" if value.is_integer() else f"{value:,.2f}"
    if unit == "minutes":
        return f"{value:,.1f} minutes"
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:.4f}" if abs(value) < 1 else f"{value:,.2f}"


def strip_links(text: str) -> str:
    """Take links and Slack pings out of text the bot is about to post; a labeled link keeps its label."""
    text = LINK.sub(lambda match: match.group(1) or "", str(text))
    return re.sub(r"[ \t]{2,}", " ", SLACK_PING.sub("", text)).strip()


def header(name: str) -> str:
    """Turn a column name into a readable header, e.g. "revenue_usd" into "Revenue"."""
    key = str(name).strip().lower()
    if key in HEADERS:
        return HEADERS[key]
    words = [word for word in re.split(r"[_\s]+", key) if word]
    if len(words) > 1 and words[-1] == "usd":
        words = words[:-1]
    text = " ".join(UPPERCASE.get(word, word) for word in words)
    return text[:1].upper() + text[1:]


def pretty_text(value) -> str:
    """Write a category value for reading, e.g. "google_pay" as "Google Pay"."""
    text = strip_links(value)
    if text.lower() in VALUE_NAMES:
        return VALUE_NAMES[text.lower()]
    if re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", text):
        return " ".join(word.capitalize() for word in text.split("_"))
    return text


@dataclass(frozen=True)
class Column:
    """One column as shown.

    Attributes
    ----------
    header : str
        Readable header.
    unit : str
        percent, usd, count, minutes, other, date, or text.
    """

    header: str
    unit: str

    @property
    def numeric(self) -> bool:
        """Whether the column holds numbers (right-aligned in a table)."""
        return self.unit not in ("date", "text")


@dataclass
class Shown:
    """An engine result laid out for reading.

    Attributes
    ----------
    layout : str
        plain (the sentence alone), table, list, or chart.
    columns : list of Column
        The columns, in order.
    rows : list of list of str
        Every cell, formatted.
    main : int
        Index of the column holding the answer's main value, or -1.
    frame : pandas.DataFrame or None
        The data behind the rows, for charts and highlights.
    note : str
        A note that follows the table or chart, e.g. why the partial month isn't plotted.
    text : str
        A text answer from the engine, in place of rows.
    chart_path : str or None
        A chart the engine drew itself.
    """

    layout: str = "plain"
    columns: list[Column] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    main: int = -1
    frame: pd.DataFrame | None = None
    note: str = ""
    text: str = ""
    chart_path: str | None = None

    def highlights(self) -> dict:
        """Return the highest and lowest rows by the main value, for a result with several rows."""
        if self.main < 0 or self.frame is None or len(self.rows) < 2:
            return {}
        values = self.frame.iloc[:, self.main]
        if values.dropna().empty:
            return {}
        high, low = int(values.idxmax()), int(values.idxmin())
        return {
            "highest": [self.rows[high][0], self.rows[high][self.main]],
            "lowest": [self.rows[low][0], self.rows[low][self.main]],
        }


def _is_number(value) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _named_unit(name: str, values: pd.Series) -> str | None:
    if RATIO_NAME.search(name) and values.dropna().between(0, 1).all():
        return "percent"
    if USD_NAME.search(name):
        return "usd"
    if MINUTES_NAME.search(name):
        return "minutes"
    return None


def _whole(values: pd.Series) -> bool:
    values = values.dropna()
    return bool((values == values.round()).all())


def _column_units(frame: pd.DataFrame, unit: str) -> tuple[dict, str | None]:
    """Pick each column's unit: by its name where the name says, and the router's unit for the main value."""
    units, numeric = {}, []
    for column in frame.columns:
        values = frame[column]
        if pd.api.types.is_bool_dtype(values) or not pd.api.types.is_numeric_dtype(values):
            units[column] = "date" if dates.as_dates(values) is not None else "text"
            continue
        numeric.append(column)
        units[column] = _named_unit(str(column), values) or ("count" if _whole(values) else "other")
    if not numeric:
        return units, None
    pick = 0 if len(frame) == 1 else -1
    named = [c for c in numeric if _named_unit(str(c), frame[c]) == unit]
    if named:
        return units, named[pick]
    free = [c for c in numeric if _named_unit(str(c), frame[c]) is None]
    if unit == "percent":
        free = [c for c in free if frame[c].dropna().between(0, 1).all() and not _whole(frame[c])]
    elif unit == "count":
        free = [c for c in free if _whole(frame[c])]
    if free and unit != "other":
        units[free[pick]] = unit
        return units, free[pick]
    return units, (free or numeric)[pick]


def _cells(values: pd.Series, unit: str, several_rows: bool) -> tuple[list[str], bool]:
    """Format one column; also say whether it holds the partial month."""
    if unit == "date":
        found = dates.as_dates(values)
        monthly = several_rows and dates.is_month_starts(found)
        partial = monthly and bool((found == dates.PARTIAL_MONTH).any())
        cells = [
            MISSING if pd.isna(v) else (dates.month_text(v) + ("*" if v == dates.PARTIAL_MONTH else "")) if monthly else dates.day_text(v)
            for v in found
        ]
        return cells, partial
    if unit == "text":
        return [MISSING if pd.isna(v) else pretty_text(v) for v in values], False
    return [MISSING if pd.isna(v) else format_value(v, unit) for v in values], False


def present(result: EngineResult, decision: Decision, layout: str | None = None) -> Shown:
    """Lay an engine result out for reading.

    Parameters
    ----------
    result : EngineResult
        A number, string, DataFrame, or chart (not an error).
    decision : Decision
        The router's terms: the unit and the shape asked for.
    layout : str, optional
        plain, table, list, or chart, for a request to show the answer
        another way. By default one row reads as a sentence, several rows
        as a table, and a chart request as a chart.

    Returns
    -------
    Shown
        For a chart, a monthly series stops at the last complete month and
        the note says so. A chart with fewer than two points falls back to
        a table.
    """
    value = result.value
    if result.kind == "chart":
        return Shown(layout="chart", chart_path=value)
    if result.kind == "string":
        return Shown(text=strip_links(value))
    if result.kind != "dataframe":
        value = pd.DataFrame({decision.metric or "value": [value]})
    frame = dates.drop_after_data(value.reset_index(drop=True))
    if layout is None:
        layout = "chart" if decision.shape == "chart" else "plain" if len(frame) == 1 else "table"
    note = ""
    if layout == "chart":
        plotted, note = dates.split_partial_month(frame)
        if len(plotted) >= 2:
            frame = plotted
        else:
            layout, note = ("plain" if len(frame) == 1 else "table"), ""
    units, main = _column_units(frame, decision.unit)
    if layout == "chart" and main is None:
        layout, note = "table", ""
    columns, cells = [], []
    for name in frame.columns:
        column_cells, partial = _cells(frame[name], units[name], len(frame) > 1)
        if partial:
            note = f"* {dates.month_text(dates.PARTIAL_MONTH)} has {dates.DATA_END.day} days of data so far."
        columns.append(Column(header(name), units[name]))
        cells.append(column_cells)
    rows = [list(row) for row in zip(*cells, strict=True)]
    main_index = list(frame.columns).index(main) if main is not None else -1
    return Shown(layout=layout, columns=columns, rows=rows, main=main_index, frame=frame, note=note)


def _table(columns: list[Column], rows: list[list[str]]) -> str:
    grid = [[column.header for column in columns], *rows]
    widths = [max(len(row[i]) for row in grid) for i in range(len(columns))]
    lines = [
        "  ".join(cell.rjust(widths[i]) if columns[i].numeric else cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
        for row in grid
    ]
    return "```\n" + "\n".join(lines) + "\n```"


def _capped(shown: Shown) -> tuple[list[list[str]], str]:
    """Keep at most 20 rows: the latest for a series of dates, otherwise the first."""
    total = len(shown.rows)
    if total <= MAX_ROWS:
        return shown.rows, ""
    if shown.columns[0].unit == "date":
        return shown.rows[-MAX_ROWS:], f"Showing the latest {MAX_ROWS} of {total} rows."
    return shown.rows[:MAX_ROWS], f"Showing the first {MAX_ROWS} of {total} rows."


def _body(shown: Shown, layout: str) -> list[str]:
    if layout == "plain" or not shown.rows:
        return []
    rows, cap_note = _capped(shown)
    if len(shown.rows) == 1:
        pairs = [[column.header, cell] for column, cell in zip(shown.columns, shown.rows[0], strict=True)]
        if layout == "list":
            return ["\n".join(f"• *{name}:* {cell}" for name, cell in pairs)]
        return [_table([Column("Measure", "text"), Column("Value", "count")], pairs)]
    if layout == "list":
        lines = []
        for row in rows:
            rest = [
                cell if len(shown.columns) == 2 else f"{column.header.lower()} {cell}"
                for column, cell in zip(shown.columns[1:], row[1:], strict=True)
            ]
            lines.append(f"• *{row[0]}:* {', '.join(rest)}")
        return ["\n".join(lines), cap_note]
    return [_table(shown.columns, rows), cap_note]


def _sentence_end(text: str) -> str:
    text = strip_links(text).replace("_", " ").strip()
    return text if not text or text.endswith((".", "!", "?")) else text + "."


def footer(decision: Decision, result: EngineResult) -> str:
    """Write the two lines under every answer: the definition and period, then the data date and source.

    The period line is never left out: when the router gave no period, it
    is read from the SQL's bounds, and failing that it says "as asked".
    """
    period = decision.period or periods.described(result.sql) or "as asked"
    terms = [
        _sentence_end(decision.definition),
        _sentence_end(f"Period: {period}"),
        _sentence_end(f"Filters: {', '.join(decision.filters)}") if decision.filters else "",
    ]
    lines = [" ".join(term for term in terms if term)]
    source = f"Data through {dates.DATA_END_TEXT}. Source: {result.source}."
    lines.append(f"{source} Reply_ `sql` _to see the query." if result.sql else source)
    return "\n".join(f"_{line}_" for line in lines if line)


def _series_frame(shown: Shown) -> pd.DataFrame:
    """Lay the result out for a chart: the x values, then one column per series.

    A long frame (text columns besides the x column, such as month, plan,
    revenue) is pivoted to one column per category, named as its cells are
    shown. A wide frame keeps every column in the main value's unit, under
    its header. The x values of a text column are written for reading.
    """
    frame, columns = shown.frame, shown.columns
    x = frame.iloc[:, 0].reset_index(drop=True)
    if columns[0].unit == "text":
        x = x.map(pretty_text)
    keys = [i for i in range(1, len(columns)) if columns[i].unit == "text"]
    if keys:
        names = [" ".join(row[i] for i in keys) for row in shown.rows]
        long = pd.DataFrame({"x": x, "series": names, "value": frame.iloc[:, shown.main].to_numpy()})
        wide = long.pivot(index="x", columns="series", values="value").reindex(columns=pd.unique(long["series"]))
        return wide.rename_axis(index=columns[0].header, columns=None).reset_index()
    picked = [i for i in range(1, len(columns)) if columns[i].unit == columns[shown.main].unit]
    return pd.DataFrame({columns[0].header: x, **{columns[i].header: frame.iloc[:, i].to_numpy() for i in picked}})


def _draw(shown: Shown, decision: Decision) -> str | None:
    from slackbot.v2.response import charts

    measure = shown.columns[shown.main].header
    label = decision.label[:1].upper() + decision.label[1:]
    title = decision.chart_title or label or measure
    try:
        # Without the router's label, the value axis is named for the measure; a series column would name one line.
        return charts.draw_chart(_series_frame(shown), title, decision.y_label or measure, shown.columns[shown.main].unit)
    except Exception as exc:  # noqa: BLE001 - a chart that won't draw falls back to a table
        logger.warning("Chart failed: %s", type(exc).__name__)
        return None


def compose(sentence: str, shown: Shown, decision: Decision, result: EngineResult, calculation: str = "") -> BotReply:
    """Write the reply: the opening sentence, the table, list, or chart numbers, and the footer.

    Parameters
    ----------
    sentence : str
        The opening sentence (for a text answer, the text itself).
    shown : Shown
        The result as laid out by ``present``.
    decision : Decision
        The router's terms, for the footer and the chart's title.
    result : EngineResult
        For the SQL and the source.
    calculation : str
        For a rate, the line under the sentence that says what its two counts counted.

    Returns
    -------
    BotReply
        Route "answer". A chart's text carries its numbers, so the image
        and the numbers go out as one message.
    """
    layout, chart_path = shown.layout, shown.chart_path
    if layout == "chart" and chart_path is None:
        chart_path = _draw(shown, decision)
        layout = "chart" if chart_path else "table"
    body = _body(shown, "table" if layout == "chart" else layout)
    parts = [strip_links(sentence), strip_links(calculation), *body, shown.note, footer(decision, result)]
    shown.layout = layout
    return BotReply(text="\n".join(part for part in parts if part), route="answer", sql=result.sql, chart_path=chart_path)


def failure_kind(error: str | None) -> str:
    """Say whether an engine error was a limit, an outage, or neither ("problem")."""
    text = error or ""
    if LIMIT_ERRORS.search(text):
        return "limit"
    if OUTAGE_ERRORS.search(text):
        return "outage"
    return "problem"


def failure_reply(result: EngineResult, failed: list[Check]) -> BotReply:
    """Write the reply for a question that failed twice.

    Parameters
    ----------
    result : EngineResult
        The last attempt: an error, or a result that failed its checks.
    failed : list of Check
        The checks that failed, if the engine did return something.

    Returns
    -------
    BotReply
        Route "error". It says whether a limit or an outage was hit and
        gives two or three next steps; error details stay in the log.
    """
    if result.kind == "error":
        text = {"limit": LIMIT_TEXT, "outage": OUTAGE_TEXT}.get(failure_kind(result.error), PROBLEM_TEXT)
    else:
        reasons = [CHECK_REASONS.get(check.name, "it didn't pass a check") for check in failed]
        text = CHECK_TEXT.format(reasons=" and ".join(reasons) or "it didn't pass my checks")
    return BotReply(text=text, route="error", sql=result.sql, chart_path=None)


def none_found(decision: Decision, result: EngineResult) -> BotReply:
    """Write the reply for a query that ran and really found nothing, twice: say so, with the footer."""
    text = f"{NONE_FOUND_TEXT}\n{footer(decision, result)}"
    return BotReply(text=text, route="answer", sql=result.sql, chart_path=None)


def secret_reply() -> BotReply:
    """Write the reply that goes out in place of one that carried a secret: no result, no SQL, no chart."""
    return BotReply(text=CHECK_TEXT.format(reasons=SECRET_REASON), route="error", sql=None, chart_path=None)
