"""Adopt an existing identity schema or create a fresh one."""
from alembic import op
import sqlalchemy as sa
from migrations.schema_0001 import Base

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    expected = set(Base.metadata.tables)
    actual = set(inspector.get_table_names()) - {"alembic_version"}
    if not actual:
        Base.metadata.create_all(connection)
        return
    if actual != expected:
        raise RuntimeError(f"Unexpected legacy schema: missing={sorted(expected-actual)}, extra={sorted(actual-expected)}. Review before migrating.")
    for name, table in Base.metadata.tables.items():
        columns = {c["name"] for c in inspector.get_columns(name)}
        missing = set(table.columns.keys()) - columns
        if missing:
            raise RuntimeError(f"Legacy table {name} missing columns: {sorted(missing)}. Review before migrating.")
    # Existing tables are adopted without dropping or rewriting any rows.

def downgrade():
    raise RuntimeError("Baseline downgrade is disabled to protect existing data.")
