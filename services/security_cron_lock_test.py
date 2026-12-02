"""Check PostgreSQL overlap protection without sending mail or changing records."""
from sqlalchemy import text
from core.database import engine
from services.security_worker_lock import security_worker_lock


def verify_overlap(db_engine):
    if db_engine.dialect.name != "postgresql":
        raise RuntimeError("Lock test requires PostgreSQL")
    with security_worker_lock(db_engine) as first:
        if first is None:
            raise RuntimeError("Worker already running; retry when idle")
        first_pid = first.execute(text("SELECT pg_backend_pid()")).scalar_one()
        first.commit()
        with db_engine.connect() as second:
            second_pid = second.execute(text("SELECT pg_backend_pid()")).scalar_one()
            if first_pid == second_pid:
                raise RuntimeError("Expected independent PostgreSQL sessions")
        with security_worker_lock(db_engine) as contender:
            if contender is not None:
                raise RuntimeError("Overlap protection failed")
        print("Concurrent acquisition blocked after commit")
    with security_worker_lock(db_engine) as recovered:
        if recovered is None:
            raise RuntimeError("Lock could not be reacquired after release")
    print("PostgreSQL overlap and release checks passed")


if __name__ == "__main__":
    verify_overlap(engine)
