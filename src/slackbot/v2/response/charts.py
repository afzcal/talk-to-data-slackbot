"""Charts for Slack replies, drawn with seaborn from the data the engine returns.

A date column becomes a line with month (or day) names; categories become
bars, sorted by value, horizontal when there are many. The value axis
always includes zero. One series has one color and no legend; up to four
series over dates get a line each, in a fixed color and marker order, with
a legend. The title says what is plotted, the axes carry their units, and
numbers get thousands separators.
"""

from slackbot.v2 import env

env.library_defaults()

import threading
import uuid
import warnings
from collections.abc import Callable
from pathlib import Path

import matplotlib
import pandas as pd
import seaborn as sns
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

from slackbot.v2.response.dates import as_dates, is_month_starts

CHART_DIR = Path(__file__).resolve().parents[4] / "exports" / "charts"
SERIES = "#257de0"
# Fixed order, never cycled; checked for color-blind separation with the dataviz palette validator.
PALETTE = (SERIES, "#e8710a", "#7f56d9", "#1a9e74")
MARKERS = ("o", "s", "^", "D")
TEXT = "#191919"
MUTED = "#666666"
GRID = "#e6e6e6"
MAX_VERTICAL_BARS = 6
RC = {
    "font.size": 11,
    "axes.titlesize": 13,
    "axes.labelsize": 11,
    "axes.edgecolor": GRID,
    "axes.labelcolor": TEXT,
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "text.color": TEXT,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
}
_lock = threading.Lock()


def _pretty(name: str) -> str:
    return str(name).replace("_", " ").strip().capitalize()


def _value_columns(frame: pd.DataFrame) -> list:
    return [c for c in frame.columns[1:] if pd.api.types.is_numeric_dtype(frame[c])]


def _formatter(unit: str, values: pd.Series, precise: bool = False) -> Callable[[float], str]:
    largest = values.abs().max()
    if unit == "usd":
        return lambda v: f"${v:,.0f}" if largest >= 100 else f"${v:,.2f}"
    if unit == "percent":
        digits = 2 if precise else 1
        return (lambda v: f"{v * 100:.{digits}f}%") if largest <= 1 else (lambda v: f"{v:.{digits}f}%")
    return (lambda v: f"{v:,.1f}") if largest < 10 else (lambda v: f"{v:,.0f}")


def _date_labels(dates: pd.Series, shown: list[int]) -> list[str]:
    """Month names (or days, for a daily series), with the year on a second line where it changes."""
    form = "%b" if is_month_starts(dates) else "%-d %b"
    if dates.dt.year.nunique() == 1:
        return [dates.iloc[i].strftime(form) for i in shown]
    labels, last_year = [], None
    for i in shown:
        date = dates.iloc[i]
        labels.append(date.strftime(form) if date.year == last_year else date.strftime(f"{form}\n%Y"))
        last_year = date.year
    return labels


def _line(ax, months: pd.Series, series: pd.DataFrame, fmt: Callable[[float], str], label: Callable[[float], str]) -> None:
    """Draw one line per column of ``series``; one line is labeled at its end, several get a legend."""
    positions = list(range(len(series)))
    for i, name in enumerate(series.columns):
        sns.lineplot(
            x=positions,
            y=series[name].to_numpy(),
            ax=ax,
            color=PALETTE[i],
            label=str(name) if len(series.columns) > 1 else None,
            linewidth=2,
            marker=MARKERS[i],
            markersize=7,
            markeredgecolor="white",
            markeredgewidth=1.5,
            solid_capstyle="round",
            errorbar=None,
            sort=False,
        )
    step = 1 if len(positions) <= 12 else 2 if len(positions) <= 24 else 3 if len(positions) <= 36 else 6
    shown = positions[::step]
    ax.set_xticks(shown)
    ax.set_xticklabels(_date_labels(months, shown))
    step_name = "Month" if is_month_starts(months) else "Day"
    ax.set_xlabel(f"{step_name} ({months.iloc[0].year})" if months.dt.year.nunique() == 1 else step_name)
    # The value axis always includes zero, so a small change doesn't look like a large one.
    values = series.stack()
    if values.min() >= 0:
        ax.set_ylim(bottom=0, top=values.max() * 1.12 or 1)
    elif values.max() <= 0:
        ax.set_ylim(top=0)
    if len(series.columns) > 1:
        # Above the plot, under the title, so it never covers a line.
        ax.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, 1), ncol=len(series.columns), fontsize=10, borderaxespad=0.2)
    else:
        last = series.iloc[:, 0]
        ax.annotate(
            label(last.iloc[-1]),
            xy=(positions[-1], last.iloc[-1]),
            xytext=(0, 9),
            textcoords="offset points",
            ha="center",
            fontsize=10,
            color=TEXT,
        )
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
    ax.grid(axis="x", visible=False)
    sns.despine(ax=ax, left=True)


def _bars(
    ax, labels: pd.Series, values: pd.Series, fmt: Callable[[float], str], label: Callable[[float], str], x_label: str
) -> None:
    order = values.sort_values(ascending=False).index
    labels, values = labels.loc[order].astype(str), values.loc[order]
    horizontal = len(values) > MAX_VERTICAL_BARS
    common = {"ax": ax, "color": SERIES, "saturation": 1, "errorbar": None, "width": 0.6, "order": list(labels)}
    if horizontal:
        sns.barplot(x=values.to_numpy(), y=labels.to_numpy(), orient="h", **common)
        ax.set_xlim(left=0)
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
        ax.grid(axis="y", visible=False)
        sns.despine(ax=ax, bottom=True)
    else:
        sns.barplot(x=labels.to_numpy(), y=values.to_numpy(), **common)
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
        ax.set_xlabel(x_label)
        ax.grid(axis="x", visible=False)
        sns.despine(ax=ax, left=True)
    ax.bar_label(ax.containers[0], labels=[label(v) for v in values], padding=3, fontsize=10, color=TEXT)


def build_figure(frame: pd.DataFrame, title: str, y_label: str, unit: str) -> Figure | None:
    """Lay out the chart.

    Parameters
    ----------
    frame : pandas.DataFrame
        The x values in the first column, then one numeric column per
        series, named as the legend should name it.
    title : str
        What the chart shows, e.g. "Monthly revenue, 2025".
    y_label : str
        The value axis label with its unit, e.g. "Revenue (USD)".
    unit : str
        usd, percent, count, minutes, or other: picks the number format.

    Returns
    -------
    matplotlib.figure.Figure or None
        None when there is nothing worth plotting (fewer than two points
        or no numeric column), when there are more series than colors,
        and for several series over categories, which bars don't draw.
    """
    value_columns = _value_columns(frame) if frame.shape[1] >= 2 else []
    if not value_columns or len(value_columns) > len(PALETTE):
        return None
    data = frame[[frame.columns[0], *value_columns]].dropna(subset=[frame.columns[0]])
    data = data.dropna(how="all", subset=value_columns).reset_index(drop=True)
    if len(data) < 2:
        return None
    series = data[value_columns].astype(float)
    value_column, values = value_columns[0], series.stack()
    fmt, label = _formatter(unit, values), _formatter(unit, values, precise=True)
    months = as_dates(data.iloc[:, 0])
    if months is None and len(value_columns) > 1:
        return None
    with sns.axes_style("whitegrid"), matplotlib.rc_context(RC), warnings.catch_warnings():
        # seaborn 0.12 trips pandas 2 deprecations on every plot; they aren't ours to fix.
        warnings.filterwarnings("ignore", category=FutureWarning, module="seaborn")
        warnings.filterwarnings("ignore", category=DeprecationWarning, module="seaborn")
        fig = Figure(figsize=(8, 5), dpi=150, facecolor="white")
        ax = fig.subplots()
        if months is not None:
            _line(ax, months, series, fmt, label)
        else:
            _bars(ax, data.iloc[:, 0], series[value_column], fmt, label, _pretty(frame.columns[0]))
        if months is not None or len(data) <= MAX_VERTICAL_BARS:
            ax.set_ylabel(y_label or _pretty(value_column))
        else:
            ax.set_xlabel(y_label or _pretty(value_column))
            ax.set_ylabel(_pretty(frame.columns[0]))
        pad = 12 if ax.get_legend() is None else 30
        ax.set_title(title or _pretty(value_column), loc="left", fontweight="semibold", pad=pad)
        fig.tight_layout()
    return fig


def draw_chart(frame: pd.DataFrame, title: str, y_label: str, unit: str, directory: Path = CHART_DIR) -> str | None:
    """Draw the chart and save it as a PNG.

    Returns
    -------
    str or None
        The PNG's absolute path, or None when there's nothing to plot.
    """
    with _lock, matplotlib.rc_context(RC):
        fig = build_figure(frame, title, y_label, unit)
        if fig is None:
            return None
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"r2v2_{uuid.uuid4().hex}.png"
        fig.savefig(path, facecolor="white")
    return str(path.resolve())
