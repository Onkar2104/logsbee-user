"""Add missing activation and session fields."""
from alembic import op
import sqlalchemy as sa
revision = "0002_user_session_fields"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None

def upgrade():
    connection = op.get_bind()
    columns = {c["name"]: c for c in sa.inspect(connection).get_columns("users")}
    if "is_active" not in columns:
        op.add_column("users", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))
        op.execute(sa.text("UPDATE users SET is_active = FALSE WHERE is_deleted = TRUE"))
    if "session_version" not in columns:
        op.add_column("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default=sa.text("0")))
    for name in ("is_active", "session_version"):
        column = next(c for c in sa.inspect(connection).get_columns("users") if c["name"] == name)
        if column["nullable"]:
            raise RuntimeError(f"Unexpected nullable users.{name}; review existing schema.")

def downgrade():
    raise RuntimeError("Downgrade would discard activation/session data; use a reviewed forward migration.")
