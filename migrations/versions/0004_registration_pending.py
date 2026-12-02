"""Distinguish new pending registrations from suspended organizations."""
from alembic import op
import sqlalchemy as sa

revision = "0004_registration_pending"
down_revision = "0003_account_security"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("accounts", sa.Column("registration_pending", sa.Boolean(),
                                       nullable=False, server_default=sa.false()))


def downgrade():
    raise RuntimeError("Downgrade would discard registration state; use a reviewed forward migration.")
