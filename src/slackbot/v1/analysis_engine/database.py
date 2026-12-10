"""One open, read-only Postgres connection for all of PandasAI's queries.

PandasAI's own connector opens a new connection for every query and never closes it;
opening one takes about half a second on the course database, against about 0.1
seconds for a query on an open connection.
"""

import threading
import warnings

import pandas as pd
import psycopg2

STATEMENT_TIMEOUT_MS = 15000


class Database:
    """A lazily opened connection that reopens once if the server drops it.

    Parameters
    ----------
    connection : dict
        ``host``, ``port``, ``database``, ``user``, and ``password``.
    """

    def __init__(self, connection: dict):
        self._connection = connection
        self._conn = None
        self._lock = threading.Lock()

    def _open(self):
        c = self._connection
        conn = psycopg2.connect(
            host=c["host"],
            port=c["port"],
            dbname=c["database"],
            user=c["user"],
            password=c["password"],
            sslmode="require",
            options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
            connect_timeout=10,
        )
        conn.set_session(readonly=True, autocommit=True)
        return conn

    def _live(self):
        if self._conn is None or self._conn.closed:
            self._conn = self._open()
        return self._conn

    def connect(self) -> None:
        """Open the connection now instead of at the first query."""
        with self._lock:
            self._live()

    def read(self, query: str, params=None) -> pd.DataFrame:
        """Run a query and return its rows, as PandasAI's connector does (NUMERIC becomes float).

        Parameters
        ----------
        query : str
        params : list | None

        Returns
        -------
        pandas.DataFrame
        """
        with self._lock:
            for attempt in (1, 2):
                conn = self._live()
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", category=UserWarning)
                        return pd.read_sql(query, conn, params=params)
                except Exception:
                    if attempt == 1 and conn.closed:
                        continue
                    raise

    def load(self, connection_info, query: str, params=None) -> pd.DataFrame:
        """PandasAI's connector signature (``load_from_postgres``); the connection info is already known."""
        return self.read(query, params)
