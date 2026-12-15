# Identity database migrations

Local MySQL (logsbee) and production PostgreSQL (voicedocs_db) share revision history, not data. Existing DATABASE_URL is reused. Back up each database independently and stop writers during initial adoption. MySQL DDL is not fully transactional. Never point these migrations at the VoiceDocs backend database.

Install requirements, then run:
    python -m alembic upgrade head
    python -m alembic current
    python -m alembic check

On PostgreSQL, migration and stamp commands prepare a 64-character
`alembic_version.version_num` column before recording revisions. An existing
32-character column is widened in the migration transaction. Revision IDs and
application tables keep their existing history. `current` and `check` leave
an existing version column's width intact, so inspecting a historical database
does not require permission to alter it.

The baseline creates tables only on an empty database, or adopts existing tables after checking expected table and column presence. It does not drop or rewrite existing rows. The second revision adds missing user fields and preserves existing values. Review constraint/type drift before deployment. Do not stamp unverified databases.

Render: set Pre-Deploy Command to python -m alembic upgrade head and retain the existing start command. If unavailable, set Start Command to sh start-render.sh (single instance only). Never run migrations during build or concurrently. Existing application create_all remains unchanged.

Future changes: generate with python -m alembic revision --autogenerate -m "description", review for both dialects, test on disposable MySQL and PostgreSQL databases, apply locally, and commit with model changes. Never autogenerate in production. Compare row counts and key records before/after adoption. Run upgrade twice, alembic check and existing tests. Stop on unexpected drift. Use reviewed forward fixes or backups for rollback.

Known intentional legacy difference: local MySQL `accounts.uq_contact` is a unique index on `contact` that is not declared in the application model and is absent on existing production PostgreSQL. Alembic ignores only this reflected, unmatched MySQL index with the expected name, table, uniqueness and column. It does not drop or create the index. Fresh databases follow the model; revisit this exception if contact uniqueness becomes a cross-database requirement. Server-default comparison is also disabled; review defaults separately.
