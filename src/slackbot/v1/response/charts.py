"""Charts for Slack, drawn here with seaborn from the rows PandasAI returns.

PandasAI only fetches the data (a DataFrame); this module draws it. That keeps every
chart in one style, and PandasAI writes less code, which is faster and one less thing
to go wrong. Colors and chrome follow the dataviz skill's reference palette (light mode).
"""

import re
import textwrap
import threading
import uuid
import warnings

import matplotlib
import matplotlib.dates as mdates
import pandas as pd
import seaborn as sns
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator, PercentFormatter

from slackbot.v1.analysis_engine.semantic_layer import REPO_ROOT

CHART_DIR = REPO_ROOT / "exports" / "charts"
DATA_END = pd.Timestamp("2026-09-24")
PARTIAL_YEAR = f"{DATA_END.year} is partial: data runs through {DATA_END:%B} {DATA_END.day}."

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK_2, GRID, BASELINE = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
STYLE = {
    "axes.edgecolor": BASELINE,
    "axes.labelcolor": INK_2,
    "axes.titlecolor": INK,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "grid.color": GRID,
    "grid.linestyle": "-",
    "grid.linewidth": 0.8,
    "text.color": INK,
    "xtick.color": INK_2,
    "ytick.color": INK_2,
    "font.size": 10,
    "axes.titlesize": 12.5,
    "axes.labelsize": 10,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "legend.fontsize": 9,
}
UNIT_LABELS = {"usd": "USD", "percent": "%", "minutes": "minutes", "count": "count"}
UNIT_WORDS = {"usd", "dollars", "pct", "percent", "percentage", "minutes", "mins"}
FIGSIZE, DPI = (5.0, 3.75), 240
YEAR = re.compile(r"\b(20\d\d)\b")
YEAR_COLUMN = re.compile(r"(^|_)years?($|_)", re.IGNORECASE)

_draw_lock = threading.RLock()


class ChartError(ValueError):
    """The rows can't be drawn as a chart; show them as a table instead."""


def _pretty(name) -> str:
    text = str(name).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def axis_label(column, unit: str) -> str:
    """A column name as an axis title, with its unit once: "revenue_usd" becomes "Revenue (USD)"."""
    unit_label = UNIT_LABELS.get(unit)
    if not unit_label:
        return _pretty(column)
    words = [w for w in str(column).split("_") if w.lower() not in UNIT_WORDS]
    return f"{_pretty('_'.join(words) or column)} ({unit_label})"


def _value_text(value: float, unit: str) -> str:
    if unit == "percent":
        return f"{value * 100:.2f}%"
    if unit == "usd":
        return f"-${abs(value):,.0f}" if value < 0 else f"${value:,.0f}"
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:,.2f}".rstrip("0").rstrip(".")


def _value_axis(axis, unit: str, top: float) -> None:
    """Thousands separators, or percentages for rates."""
    if unit == "percent":
        axis.set_major_formatter(PercentFormatter(xmax=1, decimals=None))
        return
    decimals = 0 if top >= 10 else 1 if top >= 1 else 2

    def tick(value, _pos):
        text = f"{value:,.{decimals}f}"
        return text.rstrip("0").rstrip(".") if "." in text else text

    axis.set_major_formatter(FuncFormatter(tick))


def is_year_number(values: pd.Series, name) -> bool:
    """A numeric column of years, as ``EXTRACT(YEAR ...)`` returns: a period label, not an amount."""
    if not YEAR_COLUMN.search(str(name)) or pd.api.types.is_bool_dtype(values):
        return False
    if not pd.api.types.is_numeric_dtype(values) or values.empty or values.isna().any():
        return False
    return bool((values % 1 == 0).all() and values.between(1900, 2100).all())


def is_yearly(dates: pd.Series) -> bool:
    """Dates that are all January 1 of different years, as ``DATE_TRUNC('year', ...)`` returns."""
    dates = dates.dropna()
    return bool(
        dates.nunique() > 1 and (dates.dt.month == 1).all() and (dates.dt.day == 1).all() and (dates.dt.hour == 0).all()
    )


def _time_column(df: pd.DataFrame, title: str):
    """Find the time column and convert it to datetimes in place; None if there isn't one."""
    for column in df.columns:
        values = df[column]
        if pd.api.types.is_datetime64_any_dtype(values):
            if getattr(values.dt, "tz", None) is not None:
                df[column] = values.dt.tz_localize(None)
            return column
        if values.dtype == object and values.astype(str).str.match(r"^\d{4}-\d{2}(-\d{2})?").all():
            df[column] = pd.to_datetime(values.astype(str).str[:10], format="mixed")
            return column
        if is_year_number(values, column):
            df[column] = pd.to_datetime(values.astype(int).astype(str), format="%Y")
            return column
        if "month" in str(column).lower() and pd.api.types.is_integer_dtype(values) and values.between(1, 12).all():
            year = YEAR.search(title)
            df[column] = pd.to_datetime({"year": int(year.group(1)) if year else 2000, "month": values, "day": 1})
            return column
    return None


def split_partial_month(df: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """Monthly rows without the partial month (September 2026), and whether it was in them.

    Rows that aren't by month come back as they are; so do rows that are all in the
    partial month, since there would be nothing left.
    """
    df = df.copy()
    time = _time_column(df, "")
    if time is None or is_yearly(df[time]) or not (df[time].dt.day == 1).all():
        return df, False
    partial = df[time] >= DATA_END.replace(day=1)
    if partial.all():
        return df, True
    return df[~partial].reset_index(drop=True), bool(partial.any())


def drop_after_data(df: pd.DataFrame) -> pd.DataFrame:
    """Rows dated after the data ends (2026-09-24) left out; yearly rows and rows without dates come back as they are."""
    times = df.copy()
    time = _time_column(times, "")
    if time is None or is_yearly(times[time]):
        return df
    keep = (times[time] <= DATA_END).to_numpy()
    if keep.all() or not keep.any():
        return df
    return df[keep].reset_index(drop=True)


def partial_year(df: pd.DataFrame) -> bool:
    """Whether yearly rows include the partial year, 2026."""
    df = df.copy()
    time = _time_column(df, "")
    return time is not None and is_yearly(df[time]) and df[time].max().year >= DATA_END.year


def _prepare(df: pd.DataFrame, title: str):
    """Pick the x, y, and series columns; returns (rows, x, y, hue, is_time)."""
    if df.empty:
        raise ChartError("no rows")
    df = df.copy()
    time = _time_column(df, title)
    numeric = [
        c for c in df.columns
        if c != time and pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
    ]
    labels = [c for c in df.columns if c != time and c not in numeric]
    if time is not None:
        x = time
    elif labels:
        x = labels.pop(0)
    elif len(numeric) >= 2:
        x = numeric.pop(0)
        df[x] = df[x].astype(str)
    else:
        raise ChartError("nothing to put on the x axis")
    if not numeric:
        raise ChartError("no numbers to plot")
    hue = labels[0] if labels else None
    if len(numeric) > 1 and hue is None:
        df = df.melt(id_vars=[x], value_vars=numeric, var_name="series", value_name="value")
        df["series"] = df["series"].map(_pretty)
        y, hue = "value", "series"
    else:
        y = numeric[0]
    if hue is not None:
        df[hue] = df[hue].astype(str)
        if df[hue].nunique() > len(SERIES):
            raise ChartError("more series than colors; a table reads better")
    return df, x, y, hue, time is not None


def _palette(df: pd.DataFrame, hue):
    if hue is None:
        return None, None
    order = sorted(df[hue].unique())
    return order, dict(zip(order, SERIES))


def _time_axis(ax, dates: pd.Series) -> str:
    """Month names on the x axis; returns the axis title."""
    first, last = dates.min(), dates.max()
    if is_yearly(dates):
        ax.set_xticks(sorted(dates.dropna().unique()))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        return "Year"
    if (dates.dt.day == 1).all():
        months = (last.year - first.year) * 12 + last.month - first.month + 1
        step = next(s for s in (1, 2, 3, 6, 12) if months / s <= 12)
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=range(1, 13, step)))
        same_year = first.year == last.year
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b" if same_year else "%b %Y"))
        return f"Month ({first.year})" if same_year else "Month"
    locator = mdates.AutoDateLocator()
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
    return "Date"


def _caveat(dates: pd.Series) -> str | None:
    if is_yearly(dates):
        return PARTIAL_YEAR if dates.max().year >= DATA_END.year else None
    if dates.max() >= DATA_END.replace(day=1):
        return "September 2026 is partial: the data ends on 2026-09-24."
    return None


def _plottable(df: pd.DataFrame, y: str) -> None:
    if df[y].isna().all():
        raise ChartError("every value is missing")


def _draw_time(ax, df, x, y, hue, unit) -> str:
    _plottable(df, y)
    order, palette = _palette(df, hue)
    sns.lineplot(
        data=df, x=x, y=y, hue=hue, hue_order=order, palette=palette, color=None if hue else SERIES[0],
        marker="o", markersize=6, markeredgecolor="white", markeredgewidth=1.2, linewidth=2, errorbar=None, ax=ax,
    )
    if hue is None:
        last = df.sort_values(x).iloc[-1]
        ax.annotate(_value_text(last[y], unit), (last[x], last[y]), xytext=(0, 8), textcoords="offset points",
                    ha="right", fontsize=9, color=INK)
    ax.grid(axis="y")
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    if df[y].min() >= 0:
        ax.set_ylim(bottom=0)
    _value_axis(ax.yaxis, unit, df[y].max())
    ax.set_ylabel(axis_label(y, unit))
    return _time_axis(ax, df[x])


def _draw_bars(ax, df, x, y, hue, unit) -> None:
    _plottable(df, y)
    order, palette = _palette(df, hue)
    categories = df.groupby(x, sort=False)[y].sum().sort_values(ascending=False).index.astype(str).tolist()
    sns.barplot(
        data=df.assign(**{x: df[x].astype(str)}), x=y, y=x, hue=hue, order=categories, hue_order=order,
        palette=palette, color=None if hue else SERIES[0], saturation=1, width=0.6, errorbar=None, orient="h", ax=ax,
    )
    if hue is None:
        ax.bar_label(ax.containers[0], labels=[_value_text(v, unit) for v in ax.containers[0].datavalues],
                     padding=3, fontsize=9, color=INK)
    ax.grid(axis="x")
    ax.spines["bottom"].set_visible(False)
    ax.tick_params(axis="x", length=0)
    ax.set_xlim(0, df.groupby(x)[y].max().max() * 1.2)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=4))
    _value_axis(ax.xaxis, unit, df[y].max())
    ax.set_xlabel(axis_label(y, unit))
    ax.set_ylabel(_pretty(x))


def build_figure(df: pd.DataFrame, title: str, unit: str) -> Figure:
    """Draw the rows: a line over time if there's a date column, else ranked horizontal bars.

    Parameters
    ----------
    df : pandas.DataFrame
        The rows PandasAI returned.
    title : str
        What the chart shows.
    unit : str
        count, usd, percent, minutes, or none.

    Returns
    -------
    matplotlib.figure.Figure

    Raises
    ------
    ChartError
        If the rows don't make a chart.
    """
    df, x, y, hue, is_time = _prepare(df, title)
    with _draw_lock, warnings.catch_warnings(), sns.axes_style("white"), matplotlib.rc_context(STYLE):
        warnings.simplefilter("ignore", (FutureWarning, DeprecationWarning))  # seaborn 0.12 on newer pandas
        fig = Figure(figsize=FIGSIZE, dpi=DPI)
        FigureCanvasAgg(fig)
        ax = fig.add_subplot()
        if is_time:
            ax.set_xlabel(_draw_time(ax, df, x, y, hue, unit))
            caveat = _caveat(df[x])
        else:
            _draw_bars(ax, df, x, y, hue, unit)
            caveat = None
        if ax.get_legend() is not None:
            ax.legend(title=None, frameon=False)
        ax.set_title("\n".join(textwrap.wrap(title, 48)), loc="left", pad=10)
        fig.tight_layout()
        if caveat:
            fig.text(0.01, -0.02, caveat, fontsize=8, color=INK_2)
    return fig


def draw_chart(df: pd.DataFrame, title: str, unit: str) -> str:
    """Draw the rows and save a PNG under ``exports/charts/``; returns its absolute path."""
    with _draw_lock:
        fig = build_figure(df, title, unit)
        CHART_DIR.mkdir(parents=True, exist_ok=True)
        path = CHART_DIR / f"v1_{uuid.uuid4().hex[:12]}.png"
        fig.savefig(path, dpi=DPI, bbox_inches="tight", facecolor="white")
    return str(path)
