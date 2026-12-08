"""Enforce normalized organization names and reserve pending names for 24h.

Revision ID: 0005_organization_name_reservations
Revises: 0004_simplify_account_registration, 0004_registration_pending
"""
from collections import defaultdict
from datetime import timedelta, timezone
import logging

from alembic import op
import sqlalchemy as sa

from services.organization_name import normalize_organization_name


revision = "0005_organization_name_reservations"
down_revision = ("0004_simplify_account_registration", "0004_registration_pending")
branch_labels = None
depends_on = None

log = logging.getLogger(__name__)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "accounts" not in inspector.get_table_names():
        return

    accounts = sa.Table("accounts", sa.MetaData(), autoload_with=bind)
    existing = {column["name"] for column in inspector.get_columns("accounts")}
    # Alembic may have advanced through 0004_simplify_account_registration
    # before MySQL committed DDL and a process failed. Only 0005 may remove
    # this branch's data, and only after name conflicts have been checked.
    has_pending_marker = "registration_pending" in existing
    if not has_pending_marker:
        # MySQL may commit the final DROP COLUMN before Alembic records this
        # revision. In that state all row transitions must already be complete.
        if "registration_status" not in existing:
            raise RuntimeError("registration_pending is missing before reservation state was added; review the partial migration.")
        incomplete = bind.execute(
            sa.select(sa.func.count()).select_from(accounts).where(accounts.c.registration_status.is_(None))
        ).scalar_one()
        if incomplete:
            raise RuntimeError("registration_pending is missing while reservation backfill is incomplete; review before retrying.")

    rows = bind.execute(sa.select(accounts.c.account_id, accounts.c.name)).all()
    normalized = []
    conflicts = defaultdict(list)
    for account_id, name in rows:
        display, key = normalize_organization_name(name)
        normalized.append((account_id, display, key))
        conflicts[key].append((str(account_id), display))

    duplicates = {key: members for key, members in conflicts.items() if len(members) > 1}
    if duplicates:
        report = "; ".join(
            f"{key!r}: " + ", ".join(f"{account_id} ({name!r})" for account_id, name in members)
            for key, members in sorted(duplicates.items())
        )
        raise RuntimeError(
            "Unresolved normalized organization-name conflicts. Run "
            "python -m services.organization_name_preflight, resolve each conflict "
            "manually, then retry. " + report
        )

    additions = (
        ("normalized_name", sa.Column("normalized_name", sa.String(length=512), nullable=True)),
        ("registration_expires_at", sa.Column("registration_expires_at", sa.DateTime(timezone=True), nullable=True)),
        ("registration_status", sa.Column("registration_status", sa.String(length=20), nullable=True)),
        ("registration_expired_at", sa.Column("registration_expired_at", sa.DateTime(timezone=True), nullable=True)),
        ("registration_reminder_status", sa.Column("registration_reminder_status", sa.String(length=20), nullable=True)),
        ("registration_reminder_attempts", sa.Column("registration_reminder_attempts", sa.Integer(), nullable=False, server_default="0")),
        ("registration_reminder_sent_at", sa.Column("registration_reminder_sent_at", sa.DateTime(timezone=True), nullable=True)),
        ("registration_reminder_next_attempt_at", sa.Column("registration_reminder_next_attempt_at", sa.DateTime(timezone=True), nullable=True)),
        ("registration_reminder_last_error", sa.Column("registration_reminder_last_error", sa.String(length=40), nullable=True)),
    )
    for name, column in additions:
        if name not in existing:
            op.add_column("accounts", column)

    accounts = sa.Table("accounts", sa.MetaData(), autoload_with=bind)
    for account_id, display, key in normalized:
        bind.execute(
            accounts.update().where(accounts.c.account_id == account_id).values(
                name=display,
                normalized_name=key,
            )
        )

    # Transition only clearly pending, single-user registrations. Their
    # unverified administrator remains unverified; old/suspended organizations
    # and registrations with extra users retain a permanent name reservation.
    if has_pending_marker and {"users", "user_roles"}.issubset(set(inspector.get_table_names())):
        users = sa.Table("users", sa.MetaData(), autoload_with=bind)
        for account_id, _, _ in normalized:
            account = bind.execute(
                sa.select(accounts.c.is_active, accounts.c.is_deleted, accounts.c.created_at, accounts.c.registration_pending, accounts.c.registration_status, accounts.c.registration_expires_at)
                .where(accounts.c.account_id == account_id)
            ).one()
            if account.is_active:
                bind.execute(accounts.update().where(accounts.c.account_id == account_id).values(registration_status="verified", registration_pending=False))
                continue
            if account.is_deleted:
                bind.execute(accounts.update().where(accounts.c.account_id == account_id).values(registration_status="legacy", registration_pending=False))
                continue
            if account.registration_status == "pending" and account.registration_expires_at is not None:
                # Preserve rows already transitioned by a prior attempt whose
                # DML committed before a later MySQL index operation failed.
                continue
            # An inactive organization is not necessarily an unverified
            # registration. Honor the explicit historical marker before
            # examining user verification state or assigning a deadline.
            if not account.registration_pending:
                bind.execute(accounts.update().where(accounts.c.account_id == account_id).values(registration_status="legacy"))
                continue
            members = bind.execute(
                sa.select(users.c.id, users.c.is_email_verified, users.c.is_active)
                .where(users.c.account_id == account_id, users.c.is_deleted.is_(False))
            ).all()
            if len(members) != 1 or members[0].is_email_verified:
                if members:
                    log.warning("Keeping permanent name reservation for pending account %s with nonstandard membership", account_id)
                bind.execute(accounts.update().where(accounts.c.account_id == account_id).values(registration_status="legacy", registration_pending=False))
                continue
            created_at = account.created_at
            created_at = created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at.astimezone(timezone.utc)
            bind.execute(
                users.update().where(users.c.id == members[0].id).values(is_active=False)
            )
            bind.execute(
                accounts.update().where(accounts.c.account_id == account_id).values(
                    registration_expires_at=created_at + timedelta(hours=24),
                    registration_status="pending",
                    registration_pending=False,
                )
            )

    # Use the refreshed inspector so retries after partially applied MySQL DDL
    # can safely continue without creating duplicate indexes.
    present_indexes = {index["name"] for index in sa.inspect(bind).get_indexes("accounts")}
    indexes = (
        ("uq_accounts_normalized_name", ["normalized_name"], True),
        ("ix_accounts_registration_expiration", ["registration_status", "registration_expires_at"], False),
        ("ix_accounts_registration_reminder", ["registration_status", "registration_expires_at", "registration_reminder_status", "registration_reminder_next_attempt_at"], False),
    )
    for name, columns, unique in indexes:
        if name not in present_indexes:
            op.create_index(name, "accounts", columns, unique=unique)

    # Drop the historical marker only after all its values have been consumed.
    # MySQL can commit this DDL independently; guard it so a retry succeeds.
    refreshed_columns = {column["name"] for column in sa.inspect(bind).get_columns("accounts")}
    if "registration_pending" in refreshed_columns:
        op.drop_column("accounts", "registration_pending")


def downgrade():
    raise RuntimeError(
        "Downgrade would remove normalized organization-name enforcement and reservation state. "
        "Restore a database backup if rollback is required."
    )
