"""Code check: refuse PandasAI's Python before it runs if it reaches outside the data.

PandasAI runs the model's code with ``exec`` and full builtins, in the bot's own process,
whose environment holds the API keys and the database password. The code only needs
pandas, numpy, and ``execute_sql_query``, so anything else is refused, and the refusal
goes back to the model as the error for the one retry.
"""

import ast

ALLOWED_IMPORTS = {"pandas", "numpy"}
SYSTEM_MODULES = {"os", "sys", "subprocess", "socket"}
BLOCKED_NAMES = {"open", "eval", "exec", "__import__", "compile", "getattr", "globals", "vars"} | SYSTEM_MODULES


class UnsafeCodeError(ValueError):
    """The generated code uses something the bot doesn't allow."""


def _dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _problem(node: ast.AST) -> str | None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name.split(".")[0] not in ALLOWED_IMPORTS:
                return f"import {alias.name}"
    elif isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level or module.split(".")[0] not in ALLOWED_IMPORTS:
            return f"from {module} import"
        for alias in node.names:
            if alias.name in BLOCKED_NAMES or _dunder(alias.name):
                return f"importing {alias.name}"
    elif isinstance(node, ast.Name) and (node.id in BLOCKED_NAMES or _dunder(node.id)):
        return f"the name {node.id}"
    elif isinstance(node, ast.Attribute) and (node.attr in SYSTEM_MODULES or _dunder(node.attr)):
        return f"the attribute .{node.attr}"
    return None


def check_code(code: str) -> None:
    """Raise ``UnsafeCodeError`` if the code imports, calls, or reaches anything beyond the data.

    Parameters
    ----------
    code : str
        The cleaned Python PandasAI is about to run.

    Raises
    ------
    UnsafeCodeError
        Imports other than pandas and numpy; open, eval, exec, __import__, compile, getattr,
        globals, or vars; any dunder name or attribute; and os, sys, subprocess, or socket.
    """
    for node in ast.walk(ast.parse(code)):
        problem = _problem(node)
        if problem is not None:
            raise UnsafeCodeError(f"{problem} is not allowed. Use only pandas, numpy, and execute_sql_query.")
