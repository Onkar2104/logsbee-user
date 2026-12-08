"""Migration regression tests. Never connect to the application's DATABASE_URL."""
import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest
import sqlalchemy as sa

from migrations.schema_0001 import Base as Baseline

ROOT = Path(__file__).resolve().parents[1]
HEAD = "0004_simplify_account_registration"
TABLES = set(Baseline.metadata.tables)


def cli(url, *args, success=True):
    env = dict(os.environ, DATABASE_URL=url)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=90,
    )
    output = result.stdout + result.stderr
    assert (result.returncode == 0) == success, output
    return output


@pytest.fixture
def sqlite_url(tmp_path):
    # A new, isolated file per test; never import core.database in pytest.
    return sa.URL.create("sqlite", database=str(tmp_path / "identity.sqlite")).render_as_string(hide_password=False)


def seed_legacy(engine, *, mysql_index=False):
    Baseline.metadata.create_all(engine)
    accounts = Baseline.metadata.tables["accounts"]
    roles = Baseline.metadata.tables["user_roles"]
    users = Baseline.metadata.tables["users"]
    account_id, role_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(accounts.insert(), dict(account_id=account_id, name="Migration test", contact="123456789"))
        conn.execute(roles.insert(), dict(id=role_id, account_id=account_id, name="test-role"))
        for deleted in (False, True):
            conn.execute(users.insert(), dict(
                id=uuid.uuid4(), account_id=account_id, user_role_id=role_id,
                first_name="Test", last_name="User",
                email=f"user-{int(deleted)}@example.invalid",
                password_hash="synthetic-test-value", is_deleted=deleted,
            ))
        if mysql_index:
            conn.execute(sa.text("CREATE UNIQUE INDEX uq_contact ON accounts (contact)"))


def snapshot(engine):
    # Capture every baseline table and column, not just user counts.
    with engine.connect() as conn:
        inspector = sa.inspect(conn)
        result = {}
        for name in Baseline.metadata.tables:
            present = {column["name"] for column in inspector.get_columns(name)}
            table = Baseline.metadata.tables[name]
            columns = [column for column in table.columns if column.name in present and column.name not in {"email", "contact", "is_email_verified"}]
            result[name] = sorted([tuple(row) for row in conn.execute(sa.select(*columns))], key=repr)
        return result


def user_flags(engine):
    with engine.connect() as conn:
        rows = conn.execute(sa.text(
            "SELECT email, is_active, session_version FROM users ORDER BY email"
        )).all()
    return [(email, bool(active), version) for email, active, version in rows]


def assert_head(url, engine):
    assert HEAD in cli(url, "current")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == HEAD
    inspector = sa.inspect(engine)
    assert set(inspector.get_table_names()) == TABLES | {"alembic_version", "user_sessions", "session_refresh_tokens", "user_security_events", "security_notification_outbox", "user_security_preferences"}
    assert not {"email", "contact", "is_email_verified"} & {c["name"] for c in inspector.get_columns("accounts")}
    cols = {c["name"]: c for c in inspector.get_columns("users")}
    for name in ("is_active", "session_version"):
        assert cols[name]["nullable"] is False
        assert cols[name]["default"] is not None
    assert "No new upgrade operations detected" in cli(url, "check")


def fresh_scenario(url, engine):
    cli(url, "upgrade", "head")
    assert_head(url, engine)
    before = snapshot(engine)
    cli(url, "upgrade", "head")
    assert snapshot(engine) == before


def legacy_scenario(url, engine, *, mysql_index=False):
    seed_legacy(engine, mysql_index=mysql_index)
    before = snapshot(engine)
    cli(url, "upgrade", "head")
    assert_head(url, engine)
    assert snapshot(engine) == before
    assert user_flags(engine) == [
        ("user-0@example.invalid", True, 0),
        ("user-1@example.invalid", False, 0),
    ]
    cli(url, "upgrade", "head")
    assert snapshot(engine) == before
    assert user_flags(engine)[1][1:] == (False, 0)
    if mysql_index:
        indexes = sa.inspect(engine).get_indexes("accounts")
        assert not any("contact" in (i.get("column_names") or []) for i in indexes)
        # Ensure unrelated drift is still detected.
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE INDEX ix_test_unexpected ON accounts (name)"))
        assert "ix_test_unexpected" in cli(url, "check", success=False)


def test_fresh_database(sqlite_url):
    with_engine = sa.create_engine(sqlite_url)
    try:
        fresh_scenario(sqlite_url, with_engine)
    finally:
        with_engine.dispose()


def test_legacy_database_preserves_all_rows_and_backfills(sqlite_url):
    engine = sa.create_engine(sqlite_url)
    try:
        legacy_scenario(sqlite_url, engine)
    finally:
        engine.dispose()


@pytest.mark.parametrize("existing", ["is_active", "session_version", "both"])
def test_existing_session_fields_are_preserved(sqlite_url, existing):
    engine = sa.create_engine(sqlite_url)
    try:
        seed_legacy(engine)
        before = snapshot(engine)
        with engine.begin() as conn:
            if existing in ("is_active", "both"):
                conn.execute(sa.text("ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"))
                conn.execute(sa.text("UPDATE users SET is_active = FALSE"))
            if existing in ("session_version", "both"):
                conn.execute(sa.text("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0"))
                conn.execute(sa.text("UPDATE users SET session_version = 7"))
        cli(sqlite_url, "upgrade", "head")
        assert_head(sqlite_url, engine)
        assert snapshot(engine) == before
        expected_version = 7 if existing in ("session_version", "both") else 0
        assert user_flags(engine) == [
            ("user-0@example.invalid", existing == "session_version", expected_version),
            ("user-1@example.invalid", False, expected_version),
        ]
    finally:
        engine.dispose()


def test_unexpected_legacy_table_blocks_adoption(sqlite_url):
    engine = sa.create_engine(sqlite_url)
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)"))
            conn.execute(sa.text("INSERT INTO unrelated (id) VALUES (42)"))
        assert "Unexpected legacy schema" in cli(sqlite_url, "upgrade", "head", success=False)
        with engine.connect() as conn:
            assert conn.execute(sa.text("SELECT id FROM unrelated")).scalar_one() == 42
        assert "users" not in sa.inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_downgrade_is_blocked(sqlite_url):
    engine = sa.create_engine(sqlite_url)
    try:
        legacy_scenario(sqlite_url, engine)
        before = snapshot(engine)
        flags = user_flags(engine)
        assert "Downgrade would discard" in cli(sqlite_url, "downgrade", "0001_initial_schema", success=False)
        assert_head(sqlite_url, engine)
        assert snapshot(engine) == before
        assert user_flags(engine) == flags
    finally:
        engine.dispose()


@pytest.mark.parametrize("dialect", ["mysql", "postgresql"])
@pytest.mark.parametrize("scenario", ["fresh", "legacy"])
def test_real_database(dialect, scenario):
    # Opt-in only. Each URL must name a separate EMPTY disposable database.
    # No DROP or cleanup is performed; use a new empty database for each rerun.
    key = f"LOGSBEE_TEST_{dialect.upper()}_{scenario.upper()}_URL"
    url = os.environ.get(key)
    if not url:
        pytest.skip(f"Set {key} to an empty disposable database to enable")
    parsed = sa.make_url(url)
    assert parsed.drivername == {"mysql": "mysql+mysqlconnector", "postgresql": "postgresql+psycopg"}[dialect]
    assert (parsed.database or "").startswith("logsbee_test_"), "Refusing non-test database"
    engine = sa.create_engine(parsed)
    try:
        inspector = sa.inspect(engine)
        assert not inspector.get_table_names() and not inspector.get_view_names(), "Refusing non-empty test database"
        if scenario == "fresh":
            fresh_scenario(url, engine)
        else:
            legacy_scenario(url, engine, mysql_index=(dialect == "mysql"))
    finally:
        engine.dispose()
