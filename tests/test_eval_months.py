"""The eval reads a month however the bot writes it, before the kit's text check runs."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("eval_checks", Path(__file__).parents[1] / "eval" / "checks.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)

LOWEST_MONTH = {"text": "Which month of 2026 had the lowest revenue so far?", "kind": "text", "any_of": ["January"]}


@pytest.mark.parametrize(
    "answer",
    [
        "January 2026 had the lowest revenue so far, with $68,930.",
        "Jan 2026 had the lowest revenue: $68,930.",
        "The lowest month was Jan. 2026 ($68,930).",
        "month: 2026-01, revenue: 68930",
    ],
)
def test_month_formats_pass(answer):
    assert checks.check(LOWEST_MONTH, answer)


@pytest.mark.parametrize(
    "answer",
    [
        "February 2026 had the lowest revenue so far.",
        "Feb 2026 had the lowest revenue.",
        "month: 2026-02, revenue: 69970",
        "Revenue on 2026-01-15 was $2,000.",  # a full date is left alone
    ],
)
def test_other_months_still_fail(answer):
    assert not checks.check(LOWEST_MONTH, answer)


def test_numbers_and_refusals_are_untouched():
    assert checks.check({"kind": "number", "value": 68930}, "It was $68,930 in Jan 2026.")
    assert checks.check({"kind": "refusal"}, "I can't share emails.")
