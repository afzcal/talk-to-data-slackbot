"""The out-of-scope list: topics Beam's data doesn't cover, each with the nearest question the bot can answer."""

import functools
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

OUT_OF_SCOPE_FILE = Path(__file__).with_name("out_of_scope.yaml")


@dataclass(frozen=True)
class OutOfScopeTopic:
    """One topic on the list.

    Attributes
    ----------
    topic : str
        Short name, e.g. "refunds".
    patterns : tuple of re.Pattern
        Case-insensitive patterns that mark a question as about this topic.
    exempt : tuple of re.Pattern
        Patterns that take a question back out of the topic, e.g. a trial
        word for plan changes, since trial conversion is recorded.
    reason : str
        Why the data isn't there, as a sentence fragment.
    nearest : str
        The nearest question the bot can answer.
    """

    topic: str
    patterns: tuple[re.Pattern, ...]
    reason: str
    nearest: str
    exempt: tuple[re.Pattern, ...] = ()


@functools.cache
def load_out_of_scope() -> tuple[OutOfScopeTopic, ...]:
    """Read ``out_of_scope.yaml`` once.

    Returns
    -------
    tuple of OutOfScopeTopic
        In file order.
    """
    entries = yaml.safe_load(OUT_OF_SCOPE_FILE.read_text())
    return tuple(
        OutOfScopeTopic(
            topic=entry["topic"],
            patterns=tuple(re.compile(p, re.IGNORECASE) for p in entry["patterns"]),
            reason=entry["reason"],
            nearest=entry["nearest"],
            exempt=tuple(re.compile(p, re.IGNORECASE) for p in entry.get("exempt", ())),
        )
        for entry in entries
    )
