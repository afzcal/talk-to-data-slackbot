"""Verified questions: question and SQL pairs checked against the database.

An exact match is answered with its SQL directly; otherwise the ones for
the same metric go into PandasAI's prompt as examples. Run this module to
check every pair against the database:

    poetry run python -m slackbot.v2.analysis_engine.verified
"""

import functools
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

VERIFIED_FILE = Path(__file__).with_name("verified.yaml")


@dataclass(frozen=True)
class VerifiedQuestion:
    """One checked question.

    Attributes
    ----------
    id, question, metric, period, sql : str
        What it asks, the metric and period it settles, and its SQL.
    expected : tuple of dict
        The rows the SQL returned when it was checked.
    """

    id: str
    question: str
    metric: str
    period: str
    sql: str
    expected: tuple


@functools.cache
def load_verified() -> tuple[VerifiedQuestion, ...]:
    """Read ``verified.yaml`` once."""
    entries = yaml.safe_load(VERIFIED_FILE.read_text())
    return tuple(
        VerifiedQuestion(e["id"], e["question"], e["metric"], str(e["period"]), e["sql"].strip(), tuple(e["expected"]))
        for e in entries
    )


def by_id(verified_id: str | None) -> VerifiedQuestion | None:
    """Return the verified question with this id, or None."""
    return next((v for v in load_verified() if v.id == verified_id), None)


def _words(question: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", question.lower()))


def match(question: str) -> VerifiedQuestion | None:
    """Return the verified question with the same words as ``question`` (case and punctuation aside), or None."""
    words = _words(question)
    return next((v for v in load_verified() if words and _words(v.question) == words), None)


def examples_for(metric: str, limit: int = 2) -> list[VerifiedQuestion]:
    """Return up to ``limit`` verified questions about the same metric, as examples for PandasAI."""
    return [v for v in load_verified() if v.metric == metric][:limit]


def _same(got, expected) -> bool:
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return got is not None and math.isclose(float(got), float(expected), rel_tol=1e-4, abs_tol=5e-5)
    return str(got).startswith(str(expected))


def mismatches(frame: pd.DataFrame, expected: tuple | list) -> list[str]:
    """Compare a query's rows with the checked answer.

    Returns
    -------
    list of str
        One line per difference; empty when the rows match.
    """
    if len(frame) != len(expected):
        return [f"got {len(frame)} rows, expected {len(expected)}"]
    problems = []
    for number, (got, want) in enumerate(zip(frame.to_dict("records"), expected, strict=True), start=1):
        for column, value in want.items():
            if column not in got:
                problems.append(f"row {number}: no column {column}")
            elif not _same(got[column], value):
                problems.append(f"row {number}, {column}: got {got[column]}, expected {value}")
    return problems


def main() -> int:
    """Run every verified question against the database and report any difference."""
    from slackbot.v2 import env
    from slackbot.v2.analysis_engine.database import Database
    from slackbot.v2.analysis_engine.pandasai_agent import db_connection

    env.load_engine_env()
    database = Database(db_connection(env.os.environ))
    failures = 0
    for item in load_verified():
        problems = mismatches(database.run(None, item.sql), item.expected)
        failures += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {item.id}" + "".join(f"\n     {p}" for p in problems))
    database.close()
    print(f"{len(load_verified()) - failures} of {len(load_verified())} match the database.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
