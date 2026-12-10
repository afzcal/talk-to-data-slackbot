"""Environment for v2: library defaults, ``.env``, and the model name.

``library_defaults()`` must run before PandasAI, LiteLLM, or matplotlib is
imported: it turns off PandasAI's telemetry ping and LiteLLM's remote
price list (both network calls on import) and draws charts without a GUI,
since Slack handlers run in worker threads.
"""

import functools
import os

from dotenv import dotenv_values, find_dotenv, load_dotenv

DEFAULT_MODEL = "gpt-4.1-mini"
ENGINE_KEYS = ("DB_", "OPENAI_", "LLM_MODEL")
# Besides its own settings, the engine process starts with where programs and the home folder are, the locale,
# the temp folder, and the switches library_defaults() sets. Nothing else of the bot's environment goes in.
ENGINE_BASICS = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ")
LIBRARY_SWITCHES = ("SCARF_NO_ANALYTICS", "LITELLM_LOCAL_MODEL_COST_MAP", "MPLBACKEND")


def library_defaults() -> None:
    """Set the environment defaults the libraries read on import."""
    os.environ.setdefault("SCARF_NO_ANALYTICS", "true")
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    os.environ.setdefault("MPLBACKEND", "Agg")


@functools.cache
def load() -> None:
    """Load ``.env`` once (python-dotenv; existing variables win)."""
    load_dotenv()


@functools.cache
def dotenv_file_values() -> dict:
    """Read what ``.env`` itself holds, once, by name.

    The bot searches its replies for the secrets among these too: a
    variable already set in the shell wins over ``.env``, so the file can
    hold a value the environment doesn't.
    """
    return {name: value for name, value in dotenv_values(find_dotenv()).items() if value}


def llm_model() -> str:
    """Return the model the router and PandasAI use."""
    return os.environ.get("LLM_MODEL") or DEFAULT_MODEL


@functools.cache
def load_engine_env() -> None:
    """Load only the engine's settings from ``.env``: the ``DB_*`` and ``OPENAI_*`` variables and ``LLM_MODEL``.

    The engine process never sees a Slack token, even though ``.env`` holds them.
    """
    for name, value in dotenv_values(find_dotenv()).items():
        if name.startswith(ENGINE_KEYS) and value is not None:
            os.environ.setdefault(name, value)


def engine_environment(environ: dict) -> dict:
    """Return what the engine process starts with: an allowlist, not a copy of the bot's environment.

    The engine runs code a model wrote, so it gets its own settings (the
    ``DB_*`` and ``OPENAI_*`` variables and ``LLM_MODEL``), the library
    switches, and a few basics, and no other secret the bot's shell holds.
    """
    kept = ENGINE_BASICS + LIBRARY_SWITCHES
    return {name: value for name, value in environ.items() if name in kept or name.startswith(ENGINE_KEYS)}


def drop_slack_variables() -> int:
    """Remove every Slack variable from this process's environment, and return how many there were.

    The engine process calls this: PandasAI and LiteLLM each load the whole
    ``.env`` when they're imported, Slack tokens included.
    """
    names = [name for name in os.environ if "SLACK" in name.upper()]
    for name in names:
        del os.environ[name]
    return len(names)
