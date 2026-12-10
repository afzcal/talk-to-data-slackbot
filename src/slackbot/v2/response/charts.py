"""Charts for Slack replies, drawn with seaborn from the data the engine returns.

A month column becomes a line with month names; categories become bars,
sorted by value, horizontal when there are many. One series, one color,
no legend; the title says what is plotted, the axes carry their units,
and numbers get thousands separators.
"""

from slackbot.v2 import env

env.library_defaults()

import re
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

CHART_DIR = Path(__file__).resolve().parents[4] / "exports" / "charts"
SERIES = "#257de0"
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
MONTH_TEXT = re.compile(r"^\d{4}-\d{2}(-\d{2})?([ T].*)?$")
_lock = threading.Lock()


def _pretty(name: str) -> str:
    return str(name).replace("_", " ").strip().capitalize()


def _value_column(frame: pd.DataFrame) -> str | None:
    numeric = [c for c in frame.columns[1:] if pd.api.types.is_numeric_dtype(frame[c])]
    return numeric[0] if numeric else None


def _months(column: pd.Series) -> pd.Series | None:
    if pd.api.types.is_datetime64_any_dtype(column):
        dates = column
    elif column.dtype == object and column.astype(str).str.match(MONTH_TEXT).all():
        dates = pd.to_datetime(column.astype(str))
    else:
        return None
    if getattr(dates.dt, "tz", None) is not None:
        dates = dates.dt.tz_localize(None)
    return dates.reset_index(drop=True)


def _formatter(unit: str, values: pd.Series, precise: bool = False) -> Callable[[float], str]:
    largest = values.abs().max()
    if unit == "usd":
        return lambda v: f"${v:,.0f}" if largest >= 100 else f"${v:,.2f}"
    if unit == "percent":
        digits = 2 if precise else 1
        return (lambda v: f"{v * 100:.{digits}f}%") if largest <= 1 else (lambda v: f"{v:.{digits}f}%")
    return (lambda v: f"{v:,.1f}") if largest < 10 else (lambda v: f"{v:,.0f}")


def _month_labels(months: pd.Series, shown: list[int]) -> list[str]:
    """Month names, with the year on a second line where it changes (one year: names only)."""
    if months.dt.year.nunique() == 1:
        return [months.iloc[i].strftime("%b") for i in shown]
    labels, last_year = [], None
    for i in shown:
        month = months.iloc[i]
        labels.append(month.strftime("%b") if month.year == last_year else month.strftime("%b\n%Y"))
        last_year = month.year
    return labels


def _line(ax, months: pd.Series, values: pd.Series, fmt: Callable[[float], str], label: Callable[[float], str]) -> None:
    positions = list(range(len(values)))
    sns.lineplot(
        x=positions,
        y=values.to_numpy(),
        ax=ax,
        color=SERIES,
        linewidth=2,
        marker="o",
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
    ax.set_xticklabels(_month_labels(months, shown))
    ax.set_xlabel(f"Month ({months.iloc[0].year})" if months.dt.year.nunique() == 1 else "Month")
    ax.annotate(
        label(values.iloc[-1]),
        xy=(positions[-1], values.iloc[-1]),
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
    """Lay out the chart for one series.

    Parameters
    ----------
    frame : pandas.DataFrame
        The x values in the first column, then the values to plot.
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
        or no numeric column).
    """
    if frame.shape[1] < 2 or (value_column := _value_column(frame)) is None:
        return None
    data = frame[[frame.columns[0], value_column]].dropna().reset_index(drop=True)
    if len(data) < 2:
        return None
    values = data[value_column].astype(float)
    fmt, label = _formatter(unit, values), _formatter(unit, values, precise=True)
    months = _months(data.iloc[:, 0])
    with sns.axes_style("whitegrid"), matplotlib.rc_context(RC), warnings.catch_warnings():
        # seaborn 0.12 trips pandas 2 deprecations on every plot; they aren't ours to fix.
        warnings.filterwarnings("ignore", category=FutureWarning, module="seaborn")
        warnings.filterwarnings("ignore", category=DeprecationWarning, module="seaborn")
        fig = Figure(figsize=(8, 5), dpi=150, facecolor="white")
        ax = fig.subplots()
        if months is not None:
            _line(ax, months, values, fmt, label)
        else:
            _bars(ax, data.iloc[:, 0], values, fmt, label, _pretty(frame.columns[0]))
        if months is not None or len(values) <= MAX_VERTICAL_BARS:
            ax.set_ylabel(y_label or _pretty(value_column))
        else:
            ax.set_xlabel(y_label or _pretty(value_column))
            ax.set_ylabel(_pretty(frame.columns[0]))
        ax.set_title(title or _pretty(value_column), loc="left", fontweight="semibold", pad=12)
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
