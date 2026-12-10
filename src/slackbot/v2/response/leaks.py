"""Leaks: find the bot's own secrets in text it is about to post.

The bot process knows every secret: they sit in its environment once
``.env`` is loaded, and in ``.env`` itself. The engine runs code a model
wrote from the asker's words, so whatever comes back is searched for those
values before any of it is shown, including in the forms the formatter
gives a value (another case, underscores turned into spaces, thousands
separators).
"""

import os
import re

from slackbot.v2 import env

SECRET_MARKS = ("KEY", "TOKEN", "SECRET", "PASS")
SECRET_NAMES = ("DB_USER", "DB_HOST")
# Shorter values would match ordinary words and numbers.
MIN_CHARS = 6


def is_secret(name: str) -> bool:
    """Tell whether a variable's name marks its value as a secret."""
    upper = name.upper()
    return upper in SECRET_NAMES or any(mark in upper for mark in SECRET_MARKS)


def _plain(text: str) -> str:
    return re.sub(r"[\s_,]+", "", text).casefold()


def found(*texts: str | None) -> list[str]:
    """Search text for the values of the bot's secrets.

    Parameters
    ----------
    *texts : str or None
        What is about to be posted: a reply's text, its SQL, a result's cells.

    Returns
    -------
    list of str
        The names of the secrets whose value appears, sorted; never a value.
    """
    haystack = _plain(" ".join(text for text in texts if text))
    if not haystack:
        return []
    env.load()
    known = set(os.environ.items()) | set(env.dotenv_file_values().items())
    return sorted(
        {name for name, value in known if is_secret(name) and len(_plain(value)) >= MIN_CHARS and _plain(value) in haystack}
    )
