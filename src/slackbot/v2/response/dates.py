"""Dates in replies: months and days written out, and the partial month at the end of the data.

Beam's data runs from 1 January 2022 to 24 September 2026, so August 2026
is the last complete month and September 2026 has 24 days. A monthly
chart stops at the last complete month, and the reply says so.
"""

import re

import pandas as pd

DATA_START = pd.Timestamp("2022-01-01")
DATA_END = pd.Timestamp("2026-09-24")
PARTIAL_MONTH = DATA_END.replace(day=1)
LAST_COMPLETE_MONTH = PARTIAL_MONTH - pd.offsets.MonthBegin(1)
ISO_DATE_TEXT = re.compile(r"^\d{4}-\d{2}(-\d{2})?([ T].*)?$")


def month_text(stamp: pd.Timestamp) -> str:
    """Write a month out, e.g. "May 2025"."""
    return stamp.strftime("%B %Y")


def day_text(stamp: pd.Timestamp) -> str:
    """Write a day out, e.g. "24 September 2026"."""
    return f"{stamp.day} {stamp.strftime('%B %Y')}"


DATA_END_TEXT = day_text(DATA_END)
PARTIAL_NOTE = (
    f"Through {month_text(LAST_COMPLETE_MONTH)}, the last complete month. "
    f"{month_text(PARTIAL_MONTH)} has {DATA_END.day} days of data so far, so it isn't plotted."
)


def as_dates(column: pd.Series) -> pd.Series | None:
    """Read a column as dates if it holds timestamps or ISO date text; None otherwise."""
    if pd.api.types.is_datetime64_any_dtype(column):
        found = column
    elif column.dtype == object and len(column) and column.astype(str).str.match(ISO_DATE_TEXT).all():
        found = pd.to_datetime(column.astype(str), format="ISO8601")
    else:
        return None
    if getattr(found.dt, "tz", None) is not None:
        found = found.dt.tz_localize(None)
    return found.reset_index(drop=True)


def is_month_starts(found: pd.Series) -> bool:
    """Tell a monthly series (every value the first of a month, at midnight) from other dates."""
    values = found.dropna()
    return len(values) > 0 and bool(((values.dt.day == 1) & (values == values.dt.normalize())).all())


def split_partial_month(frame: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Drop the partial month from a monthly series before plotting it.

    Parameters
    ----------
    frame : pandas.DataFrame
        The x values in the first column.

    Returns
    -------
    tuple of (pandas.DataFrame, str)
        The frame through the last complete month, and the note that says
        why the partial month isn't plotted. The note also goes with a
        series that already stops at the last complete month. A frame that
        isn't a monthly series, or ends earlier, comes back as it is with
        an empty note.
    """
    if frame.shape[1] == 0:
        return frame, ""
    found = as_dates(frame.iloc[:, 0])
    if found is None or not is_month_starts(found):
        return frame, ""
    complete = (found <= LAST_COMPLETE_MONTH).to_numpy()
    if complete.all():
        return frame, PARTIAL_NOTE if found.max() == LAST_COMPLETE_MONTH else ""
    return frame[complete].reset_index(drop=True), PARTIAL_NOTE


def drop_after_data(frame: pd.DataFrame) -> pd.DataFrame:
    """Leave out the rows of a monthly series dated after the month the data ends in, which hold nothing yet."""
    found = as_dates(frame.iloc[:, 0]) if frame.shape[1] and len(frame) > 1 else None
    if found is None or not is_month_starts(found):
        return frame
    return frame[(found.isna() | (found <= PARTIAL_MONTH)).to_numpy()].reset_index(drop=True)
