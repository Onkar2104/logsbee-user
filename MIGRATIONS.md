# Identity database migrations

Local MySQL (logsbee) and production PostgreSQL (voicedocs_db) share revision history, not data. Existing DATABASE_URL is reused. Back up each database independently and stop writers during initial adoption. MySQL DDL is not fully transactional. Never point these migrations at the VoiceDocs backend database.

Install requirements, then run:
    python -m alembic upgrade head
    python -m alembic current
    python -m alembic check

The baseline creates tables only on an empty database, or adopts existing tables after checking expected table and column presence. It does not drop or rewrite existing rows. The second revision adds missing user fields and preserves existing values. Review constraint/type drift before deployment. Do not stamp unverified databases.

Render: set Pre-Deploy Command to python -m alembic upgrade head and retain the existing start command. If unavailable, set Start Command to sh start-render.sh (single instance only). Never run migrations during build or concurrently. Existing application create_all remains unchanged.

Future changes: generate with python -m alembic revision --autogenerate -m "description", review for both dialects, test on disposable MySQL and PostgreSQL databases, apply locally, and commit with model changes. Never autogenerate in production. Compare row counts and key records before/after adoption. Run upgrade twice, alembic check and existing tests. Stop on unexpected drift. Use reviewed forward fixes or backups for rollback.
