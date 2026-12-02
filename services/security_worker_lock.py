"""Session-scoped, non-blocking database lock for the security worker."""
from contextlib import contextmanager
from hashlib import sha256
from sqlalchemy import text

# Stable namespace, distinct from other product jobs.
POSTGRES_LOCK_ID = int.from_bytes(sha256(b"docsbee.identity.security_worker.v1").digest()[:8], "big", signed=True)


@contextmanager
def security_worker_lock(engine):
    """Yield a locked connection, or None if another worker holds the lock.

    Keep the physical connection checked out across all worker commits.
    MySQL locks are server-wide, so namespace by database.
    Unsupported engines fail closed; unit tests use run_cycle directly.
    """
    dialect = engine.dialect.name
    if dialect not in {"postgresql", "mysql", "mariadb"}:
        raise RuntimeError("Security worker scheduling requires PostgreSQL or MySQL")
    with engine.connect() as connection:
        if dialect == "postgresql":
            acquire = text("SELECT pg_try_advisory_lock(:key)")
            release = text("SELECT pg_advisory_unlock(:key)")
            key = POSTGRES_LOCK_ID
        else:
            acquire = text("SELECT GET_LOCK(:key, 0)")
            release = text("SELECT RELEASE_LOCK(:key)")
            database = engine.url.database or ""
            key = "docsbee.security." + sha256(database.encode()).hexdigest()[:40]

        acquired = connection.execute(acquire, {"key": key}).scalar_one()
        if acquired is None:
            raise RuntimeError("Database could not acquire the security worker lock")
        if not acquired:
            connection.rollback()
            yield None
            return
        try:
            # The lock is session-scoped, not transaction-scoped.
            connection.commit()
            yield connection
        finally:
            try:
                connection.rollback()
                released = connection.execute(release, {"key": key}).scalar_one()
                if not released:
                    raise RuntimeError("Security worker lock release was not confirmed")
                connection.commit()
            except BaseException:
                # Never return a potentially locked connection to the pool.
                connection.invalidate()
                raise
