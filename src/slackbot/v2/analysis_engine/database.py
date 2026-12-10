"""The engine's own Postgres connections: opened once, reused for every query.

PandasAI's Postgres loader opens a new connection (with its TLS handshake)
for every query and never closes it. ``Database.run`` has the same
signature as that loader, so PandasAI's SQL checks still run first and
only the connection underneath changes.
"""

import warnings

import pandas as pd
from psycopg2.pool import ThreadedConnectionPool

STATEMENT_TIMEOUT_MS = 15_000
MAX_CONNECTIONS = 4


class Database:
    """A small pool of read-only connections with a statement timeout.

    Parameters
    ----------
    connection : dict
        host, port, database, user, and password (from ``db_connection``).
    pool_class : type
        ``ThreadedConnectionPool``; a fake in tests.
    """

    def __init__(self, connection: dict, pool_class: type = ThreadedConnectionPool):
        self._pool = pool_class(
            1,
            MAX_CONNECTIONS,
            host=connection["host"],
            port=connection["port"],
            dbname=connection["database"],
            user=connection["user"],
            password=connection["password"],
            sslmode="require",
            connect_timeout=10,
            options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        )

    def run(self, connection_info, query: str, params: list | None = None) -> pd.DataFrame:
        """Run one query and return its rows.

        Parameters
        ----------
        connection_info : Any
            Ignored; PandasAI passes the dataset's connection here.
        query : str
            SQL that PandasAI has already checked and rewritten.
        params : list or None
            Query parameters, if any.

        Returns
        -------
        pandas.DataFrame
            A connection the server dropped is replaced and the query run
            once more; any other error is raised.
        """
        for attempt in (1, 2):
            conn = self._pool.getconn()
            dropped = False
            try:
                if not conn.autocommit:
                    conn.autocommit = True
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    return pd.read_sql(query, conn, params=params)
            except Exception:
                dropped = bool(conn.closed)
                if dropped and attempt == 1:
                    continue
                raise
            finally:
                self._pool.putconn(conn, close=dropped)
        raise AssertionError("unreachable")

    def close(self) -> None:
        """Close every connection in the pool."""
        self._pool.closeall()
