"""Distinguish pending registrations from suspended organizations.

Revision ID: 0004_registration_pending
Revises: 0003_account_security
"""
from alembic import op
import sqlalchemy as sa


revision = "0004_registration_pending"
down_revision = "0003_account_security"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "accounts" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("accounts")}
    if "registration_pending" not in columns:
        op.add_column(
            "accounts",
            sa.Column("registration_pending", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade():
    raise RuntimeError("Downgrade would discard registration state; use a reviewed forward migration.")
