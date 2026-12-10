"""The small JSON LLM calls the router and the writer make (PandasAI makes its own).

LiteLLM is imported on first use, not on import, and ``.env`` is loaded then too.
"""

import logging
import os

from dotenv import load_dotenv

DEFAULT_MODEL = "gpt-4.1-mini"

_ready = False


def _setup() -> None:
    global _ready
    if not _ready:
        load_dotenv()
        logging.getLogger("LiteLLM").setLevel(logging.WARNING)
        _ready = True


def model() -> str:
    """The model from ``LLM_MODEL``, the same one PandasAI uses."""
    return os.environ.get("LLM_MODEL", DEFAULT_MODEL)


def complete_json(messages: list[dict], max_tokens: int = 300) -> str:
    """One chat completion in JSON mode at temperature 0; returns the JSON text.

    Parameters
    ----------
    messages : list of dict
        Chat messages; one must mention JSON.
    max_tokens : int

    Returns
    -------
    str
    """
    from litellm import completion

    _setup()
    response = completion(
        model=model(),
        messages=messages,
        temperature=0,
        max_tokens=max_tokens,
        response_format={"type": "json_object"},
        timeout=20,
    )
    return response.choices[0].message.content


def warm_up() -> None:
    """Make one tiny call: the first LLM call in a process takes about 2 seconds longer."""
    from litellm import completion

    _setup()
    completion(model=model(), messages=[{"role": "user", "content": "Reply with ok."}], max_tokens=1, timeout=20)
