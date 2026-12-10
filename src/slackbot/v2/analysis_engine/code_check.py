"""Code check: what PandasAI's generated code may not do, read from its syntax tree before it runs.

The code the model writes runs with ``exec`` in the engine process, next
to the database login and the OpenAI key, and the question's own words
reach the prompt it is written from. This refuses the cheapest ways out:
imports other than pandas, numpy, and datetime; the builtins that open
files, run text as code, or look names up by text; and double-underscore
names. It is a cheap wall, not a sandbox: a module that pandas or
matplotlib already holds can still be reached through their attributes.
"""

import ast

ALLOWED_IMPORTS = ("pandas", "numpy", "datetime")
FORBIDDEN_NAMES = ("open", "eval", "exec", "compile", "__import__", "getattr", "globals", "vars")
RULES = (
    "Only pandas, numpy, and datetime may be imported. The code may not use open, eval, exec, compile, __import__, "
    "getattr, globals, or vars, or any double-underscore name. Get the data with execute_sql_query only."
)


class UnsafeCode(Exception):
    """Generated code the check refused. None of it ran."""


def _dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _problem(node: ast.AST) -> str | None:
    modules = []
    if isinstance(node, ast.Import):
        modules = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom):
        modules = ["." * node.level + (node.module or "")]
    for module in modules:
        if module.split(".")[0] not in ALLOWED_IMPORTS:
            return f"it imports {module}"
    if isinstance(node, ast.Name) and (node.id in FORBIDDEN_NAMES or _dunder(node.id)):
        return f"it uses {node.id}"
    if isinstance(node, ast.Attribute) and _dunder(node.attr):
        return f"it uses the attribute {node.attr}"
    return None


def check(code: str) -> None:
    """Refuse generated code that reaches outside the data.

    Parameters
    ----------
    code : str
        The Python PandasAI is about to run.

    Raises
    ------
    UnsafeCode
        Naming the first thing found and the rules, on one line, so the
        retry's prompt can say what to avoid.
    """
    for node in ast.walk(ast.parse(code)):
        problem = _problem(node)
        if problem:
            raise UnsafeCode(f"The code was not run because {problem}. {RULES}")
