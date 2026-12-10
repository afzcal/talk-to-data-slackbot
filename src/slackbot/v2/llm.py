"""The bot's own LLM calls (the router and the opening sentence), through LiteLLM.

PandasAI's calls are separate: they happen in the engine process.
"""

from slackbot.v2 import env


def complete(messages: list[dict], *, max_tokens: int, timeout: float, json_mode: bool = False) -> tuple[str, int]:
    """Send chat messages to the model at temperature 0.

    Parameters
    ----------
    messages : list of dict
        Chat messages (role and content).
    max_tokens : int
        Cap on the reply's length.
    timeout : float
        Seconds to wait.
    json_mode : bool
        Ask for a JSON object.

    Returns
    -------
    tuple of (str, int)
        The reply's text and the tokens the call used.
    """
    env.load()
    env.library_defaults()
    import litellm

    extra = {"response_format": {"type": "json_object"}} if json_mode else {}
    response = litellm.completion(
        model=env.llm_model(), messages=messages, temperature=0, max_tokens=max_tokens, timeout=timeout, **extra
    )
    tokens = getattr(getattr(response, "usage", None), "total_tokens", 0) or 0
    return response.choices[0].message.content, tokens
