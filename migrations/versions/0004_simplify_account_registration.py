"""Remove organization contact data and organization email verification.

Revision ID: 0004_simplify_account_registration
Revises: 0003_account_security
"""
from alembic import op
import sqlalchemy as sa


revision = "0004_simplify_account_registration"
down_revision = "0003_account_security"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "accounts" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("accounts")}
    removable = {"email", "contact", "is_email_verified"} & columns
    # MySQL requires indexes to be removed before their indexed columns.
    for index in inspector.get_indexes("accounts"):
        if removable.intersection(index.get("column_names") or []):
            op.drop_index(index["name"], table_name="accounts")
    for column in ("email", "contact", "is_email_verified"):
        if column in removable:
            op.drop_column("accounts", column)


def downgrade():
    raise RuntimeError(
        "Downgrade would discard permanently removed organization contact data. "
        "Restore a database backup if rollback is required."
    )
