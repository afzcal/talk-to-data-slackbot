"""Environment for v2: library defaults, ``.env``, and the model name.

``library_defaults()`` must run before PandasAI, LiteLLM, or matplotlib is
imported: it turns off PandasAI's telemetry ping and LiteLLM's remote
price list (both network calls on import) and draws charts without a GUI,
since Slack handlers run in worker threads.
"""

import functools
import os

from dotenv import load_dotenv

DEFAULT_MODEL = "gpt-4.1-mini"


def library_defaults() -> None:
    """Set the environment defaults the libraries read on import."""
    os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    os.environ.setdefault("MPLBACKEND", "Agg")


@functools.cache
def load() -> None:
    """Load ``.env`` once (python-dotenv; existing variables win)."""
    load_dotenv()


def llm_model() -> str:
    """Return the model the router and PandasAI use."""
    return os.environ.get("LLM_MODEL") or DEFAULT_MODEL
