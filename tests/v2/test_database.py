import sqlite3
from typing import ClassVar

import pytest

from slackbot.v2.analysis_engine.database import Database

CONNECTION = {
    "host": "db.example.invalid",
    "port": 5432,
    "database": "beam",
    "user": "reader",
    "password": "not-a-real-password",
}


class FakeConnection:
    """A DB-API connection over in-memory SQLite that can play a dropped connection."""

    def __init__(self, dropped=False):
        self._db = sqlite3.connect(":memory:")
        self.autocommit = False
        self.closed = 0
        self.dropped = dropped

    def cursor(self):
        if self.dropped:
            self.closed = 2
            raise sqlite3.OperationalError("server closed the connection unexpectedly")
        return self._db.cursor()

    def commit(self):
        pass

    def rollback(self):
        pass


class FakePool:
    instances: ClassVar[list] = []

    def __init__(self, minconn, maxconn, **kwargs):
        self.minconn, self.maxconn, self.kwargs = minconn, maxconn, kwargs
        self.waiting = []
        self.returned = []
        self.closed_all = False
        FakePool.instances.append(self)

    def getconn(self):
        return self.waiting.pop(0) if self.waiting else FakeConnection()

    def putconn(self, conn, close=False):
        self.returned.append((conn, close))

    def closeall(self):
        self.closed_all = True


@pytest.fixture
def db():
    return Database(CONNECTION, pool_class=FakePool)


def test_the_pool_opens_with_ssl_and_a_15_second_statement_timeout(db):
    pool = FakePool.instances[-1]
    assert (pool.minconn, pool.maxconn) == (1, 4)
    assert pool.kwargs["sslmode"] == "require"
    assert pool.kwargs["options"] == "-c statement_timeout=15000"
    assert (pool.kwargs["host"], pool.kwargs["port"], pool.kwargs["dbname"]) == ("db.example.invalid", 5432, "beam")


def test_run_returns_a_dataframe_and_hands_the_connection_back(db):
    frame = db.run(None, "SELECT 1 AS n, 2.5 AS x")
    assert frame.to_dict("records") == [{"n": 1, "x": 2.5}]
    conn, close = FakePool.instances[-1].returned[-1]
    assert close is False
    assert conn.autocommit is True


def test_a_dropped_connection_is_replaced_once(db):
    pool = FakePool.instances[-1]
    pool.waiting = [FakeConnection(dropped=True), FakeConnection()]
    assert db.run(None, "SELECT 1 AS n")["n"].tolist() == [1]
    assert [close for _, close in pool.returned] == [True, False]


def test_a_query_error_is_raised_without_a_retry(db):
    pool = FakePool.instances[-1]
    with pytest.raises(Exception, match="missing_table"):
        db.run(None, "SELECT * FROM missing_table")
    assert [close for _, close in pool.returned] == [False]


def test_close_closes_every_connection(db):
    db.close()
    assert FakePool.instances[-1].closed_all
