import psycopg2
import pytest

from slackbot.v1.analysis_engine import database
from slackbot.v1.analysis_engine.database import Database

CONNECTION = {"host": "db.example", "port": 5432, "database": "beam", "user": "reader", "password": "not-a-secret"}


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None

    def execute(self, sql, *args):
        self.conn.queries.append(sql)
        if self.conn.fail_with is not None:
            error, self.conn.fail_with = self.conn.fail_with, None
            if self.conn.break_on_fail:
                self.conn.closed = 2
            raise error
        self.description = [("n", None, None, None, None, None, None)]

    def fetchall(self):
        return [(7,)]

    def close(self):
        pass


class FakeConnection:
    """Enough of a psycopg2 connection for pandas.read_sql."""

    def __init__(self):
        self.closed = 0
        self.queries = []
        self.fail_with = None
        self.break_on_fail = False
        self.session = None

    def cursor(self):
        return FakeCursor(self)

    def set_session(self, **kwargs):
        self.session = kwargs

    def rollback(self):
        pass

    def close(self):
        self.closed = 1


@pytest.fixture
def connections(monkeypatch):
    made = []

    def fake_connect(**kwargs):
        conn = FakeConnection()
        conn.kwargs = kwargs
        made.append(conn)
        return conn

    monkeypatch.setattr(psycopg2, "connect", fake_connect)
    return made


def test_connection_is_read_only_with_ssl_and_a_timeout(connections):
    Database(CONNECTION).connect()
    kwargs = connections[0].kwargs
    assert kwargs["sslmode"] == "require"
    assert "statement_timeout=15000" in kwargs["options"]
    assert kwargs["dbname"] == "beam"
    assert connections[0].session == {"readonly": True, "autocommit": True}


def test_queries_reuse_one_connection(connections):
    db = Database(CONNECTION)
    assert db.read("SELECT 1 AS n")["n"].tolist() == [7]
    assert db.read("SELECT 2 AS n")["n"].tolist() == [7]
    assert len(connections) == 1
    assert connections[0].queries == ["SELECT 1 AS n", "SELECT 2 AS n"]


def test_a_dropped_connection_is_reopened_once(connections):
    db = Database(CONNECTION)
    db.connect()
    connections[0].fail_with = psycopg2.OperationalError("server closed the connection unexpectedly")
    connections[0].break_on_fail = True
    assert db.read("SELECT 1 AS n")["n"].tolist() == [7]
    assert len(connections) == 2


def test_a_query_error_on_a_live_connection_is_not_retried(connections):
    db = Database(CONNECTION)
    db.connect()
    connections[0].fail_with = psycopg2.ProgrammingError('column "x" does not exist')
    with pytest.raises(Exception, match="does not exist"):
        db.read("SELECT x FROM users")
    assert len(connections) == 1
    assert connections[0].queries == ["SELECT x FROM users"]


def test_load_has_pandasai_connector_signature(connections):
    db = Database(CONNECTION)
    assert db.load(object(), "SELECT 1 AS n", None)["n"].tolist() == [7]


def test_module_has_no_open_connection_on_import():
    assert not hasattr(database, "_conn")
