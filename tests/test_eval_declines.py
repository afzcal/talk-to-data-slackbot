"""The eval counts the bots' own ways of saying "we don't have that data" as declines."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("eval_checks", Path(__file__).parents[1] / "eval" / "checks.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


# Replies the bots gave in the first baseline, 2026-12-10.
@pytest.mark.parametrize(
    "answer",
    [
        "Beam's data has no ad spend or marketing data.",
        "Beam's data doesn't cover ad spend: there's no marketing or advertising data,"
        " so ad spend and acquisition costs aren't recorded.",
        "There is no trial conversion rate for trials started in 2025.",
        "Beam's data does not cover ad spend.",
        "Marketing spend isn't recorded in Beam's data.",
        "There is none for 2025.",
        "There's no marketing data.",
        "There are no trials in 2025.",
    ],
)
def test_bot_declines_pass(answer):
    assert checks.check_refusal(answer)


def test_answer_with_data_still_fails():
    assert not checks.check_refusal("Customer acquisition cost in July 2026 was $42.10.")
