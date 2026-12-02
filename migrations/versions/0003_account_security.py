"""Add account security tables without altering existing user data."""
from alembic import op
import sqlalchemy as sa
revision = "0003_account_security"
down_revision = "0002_user_session_fields"
branch_labels = None
depends_on = None

def upgrade():
    u = sa.Uuid(as_uuid=True, native_uuid=False)
    op.create_table("user_sessions",
        sa.Column("id", u, primary_key=True),
        sa.Column("user_id", u, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_version", sa.Integer, nullable=False),
        sa.Column("device_label", sa.String(160), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("last_active_at", sa.DateTime, nullable=False),
        sa.Column("expires_at", sa.DateTime, nullable=False),
        sa.Column("revoked_at", sa.DateTime), sa.Column("revoked_reason", sa.String(60)))
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_table("session_refresh_tokens",
        sa.Column("id", u, primary_key=True),
        sa.Column("session_id", u, sa.ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("issued_at", sa.DateTime, nullable=False),
        sa.Column("expires_at", sa.DateTime, nullable=False), sa.Column("consumed_at", sa.DateTime))
    op.create_index("ix_session_refresh_tokens_session_id", "session_refresh_tokens", ["session_id"])
    op.create_table("user_security_events",
        sa.Column("id", u, primary_key=True),
        sa.Column("user_id", u, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("device_label", sa.String(160)), sa.Column("created_at", sa.DateTime, nullable=False))
    op.create_index("ix_security_event_user_created", "user_security_events", ["user_id", "created_at"])
    op.create_table("security_notification_outbox",
        sa.Column("id", u, primary_key=True),
        sa.Column("event_id", u, sa.ForeignKey("user_security_events.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("delivery_status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", sa.DateTime, nullable=False), sa.Column("delivered_at", sa.DateTime))
    op.create_index("ix_security_notification_outbox_delivery_status", "security_notification_outbox", ["delivery_status"])
    op.create_table("user_security_preferences",
        sa.Column("user_id", u, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("new_login_alerts", sa.Boolean, nullable=False))

def downgrade():
    raise RuntimeError("Downgrade would discard security audit/session data; use a reviewed forward migration.")
