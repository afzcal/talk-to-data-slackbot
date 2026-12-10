"""Make PandasAI 3.0.0 keep Postgres SQL as Postgres.

PandasAI rewrites every query twice with sqlglot before running it, and both rewrites
read the SQL as generic SQL instead of Postgres:

- `SQLParser.replace_table_and_column_names` (called by the Agent) parses the query and
  writes it back out in generic SQL, which drops TO_CHAR's format string
  (`TO_CHAR(d, 'YYYY-MM')` becomes `CAST(d AS TEXT)`).
- `SQLParser.transpile_sql_dialect` (called by the SQL loader without a source dialect)
  reads generic SQL and writes Postgres, and wraps `100.0 * x` in a DOUBLE PRECISION cast
  before a division. Postgres has no `ROUND(double precision, integer)`, so the query fails.

`apply()` swaps in versions of both that read and write Postgres. Call it once, before
asking PandasAI anything. It only touches Postgres queries; PandasAI's DuckDB path for
local dataframes is unchanged. PandasAI 3.0.0 is the last release, so the patch checks
the installed version and refuses any other.
"""

from importlib.metadata import version

DIALECT = "postgres"
PATCHED_VERSION = "3.0.0"
_applied = False


def _installed_version() -> str:
    return version("pandasai")


def apply() -> None:
    """Patch PandasAI's SQL rewrites to read and write Postgres. Safe to call more than once."""
    global _applied
    if _applied:
        return
    installed = _installed_version()
    if installed != PATCHED_VERSION:
        raise RuntimeError(
            f"slackbot.pandasai_postgres patches PandasAI {PATCHED_VERSION}, but {installed} is installed; "
            "check whether the patch is still needed and still correct."
        )

    from pandasai.query_builders.sql_parser import SQLParser
    from sqlglot import ParseError, exp, parse_one
    from sqlglot.optimizer.qualify_columns import quote_identifiers

    original_transpile = SQLParser.transpile_sql_dialect

    def replace_table_and_column_names(query, table_mapping):
        """PandasAI 3.0.0's version, reading and writing Postgres instead of generic SQL."""
        parsed_mapping = {}
        for key, value in table_mapping.items():
            try:
                parsed_mapping[key] = parse_one(value, read=DIALECT)
            except ParseError:
                raise ValueError(f"{value} is not a valid SQL expression")

        def transform_node(node):
            if isinstance(node, exp.Table) and node.name in table_mapping:
                alias = node.alias or node.name
                mapped_value = parsed_mapping[node.name]
                if isinstance(mapped_value, exp.Alias):
                    return exp.Subquery(this=mapped_value.this.this, alias=alias)
                if isinstance(mapped_value, exp.Column):
                    return exp.Table(this=mapped_value.this, alias=alias)
                return exp.Subquery(this=mapped_value, alias=alias)
            return node

        parsed = parse_one(query, read=DIALECT)
        transformed = parsed.transform(transform_node).transform(quote_identifiers)
        return transformed.sql(dialect=DIALECT, pretty=True)

    def transpile_sql_dialect(query, to_dialect, from_dialect=None):
        """Read Postgres when the target is Postgres; anything else goes to PandasAI's own version."""
        if to_dialect == DIALECT and from_dialect is None:
            from_dialect = DIALECT
        return original_transpile(query, to_dialect, from_dialect)

    SQLParser.replace_table_and_column_names = staticmethod(replace_table_and_column_names)
    SQLParser.transpile_sql_dialect = staticmethod(transpile_sql_dialect)
    _applied = True
