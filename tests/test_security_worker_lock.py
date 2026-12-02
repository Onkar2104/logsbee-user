from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from services.security_worker_lock import security_worker_lock


class FakeConnection:
    def __init__(self, results):
        self.results = iter(results)
        self.commands = []
        self.invalidated = False

    def execute(self, statement, parameters):
        self.commands.append((str(statement), parameters))
        value = next(self.results)
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(scalar_one=lambda: value)

    def commit(self):
        self.commands.append(("commit", {}))

    def rollback(self):
        self.commands.append(("rollback", {}))

    def invalidate(self):
        self.invalidated = True


class FakeEngine:
    def __init__(self, dialect, results):
        self.dialect = SimpleNamespace(name=dialect)
        self.url = SimpleNamespace(database="identity_test")
        self.connection = FakeConnection(results)

    @contextmanager
    def connect(self):
        yield self.connection


@pytest.mark.parametrize("dialect,acquire,release", [
    ("postgresql", "pg_try_advisory_lock", "pg_advisory_unlock"),
    ("mysql", "GET_LOCK", "RELEASE_LOCK"),
])
def test_lock_spans_worker_commits(dialect, acquire, release):
    engine = FakeEngine(dialect, [True, True])
    with security_worker_lock(engine) as connection:
        assert connection is engine.connection
        connection.commit()
        assert not any(release in command for command, _ in connection.commands)
    commands = engine.connection.commands
    assert acquire in commands[0][0]
    assert release in commands[-2][0]
    assert commands[0][1] == commands[-2][1]


@pytest.mark.parametrize("dialect", ["postgresql", "mysql"])
def test_busy_worker_does_not_execute_or_release(dialect):
    engine = FakeEngine(dialect, [False])
    with security_worker_lock(engine) as connection:
        assert connection is None
    assert len(engine.connection.commands) == 2


def test_lock_released_after_worker_error():
    engine = FakeEngine("postgresql", [True, True])
    with pytest.raises(ValueError):
        with security_worker_lock(engine):
            raise ValueError("worker failed")
    assert any("pg_advisory_unlock" in command for command, _ in engine.connection.commands)


def test_release_failure_discards_connection():
    engine = FakeEngine("mysql", [True, None])
    with pytest.raises(RuntimeError):
        with security_worker_lock(engine):
            pass
    assert engine.connection.invalidated


def test_unknown_engine_fails_closed():
    with pytest.raises(RuntimeError):
        with security_worker_lock(FakeEngine("sqlite", [])):
            pass
