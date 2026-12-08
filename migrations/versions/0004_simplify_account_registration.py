"""Remove organization contact data and organization email verification.

Revision ID: 0004_simplify_account_registration
Revises: 0003_account_security
"""
from alembic import op
import sqlalchemy as sa
from collections import defaultdict

from services.organization_name import normalize_organization_name


revision = "0004_simplify_account_registration"
down_revision = "0003_account_security"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "accounts" not in inspector.get_table_names():
        return

    # Name conflicts must be diagnosed before MySQL commits any destructive
    # DDL. This also protects upgrades that start on the sibling registration
    # pending branch, where this revision runs before merge revision 0005.
    accounts = sa.Table("accounts", sa.MetaData(), autoload_with=bind)
    groups = defaultdict(list)
    for account_id, name in bind.execute(sa.select(accounts.c.account_id, accounts.c.name)):
        try:
            display, key = normalize_organization_name(name)
        except ValueError as exc:
            raise RuntimeError(
                f"Invalid organization name for account {account_id}: {exc}. "
                "Resolve names before retrying the migration."
            ) from None
        groups[key].append((str(account_id), display))
    duplicates = {key: values for key, values in groups.items() if len(values) > 1}
    if duplicates:
        report = "; ".join(
            f"{key!r}: " + ", ".join(f"{account_id} ({name!r})" for account_id, name in values)
            for key, values in sorted(duplicates.items())
        )
        raise RuntimeError("Unresolved normalized organization-name conflicts before destructive migration: " + report)

    columns = {column["name"] for column in inspector.get_columns("accounts")}
    removable = {"email", "contact", "is_email_verified"} & columns
    # MySQL requires indexes to be removed before their indexed columns.
    present_indexes = {index["name"] for index in inspector.get_indexes("accounts")}
    for index in inspector.get_indexes("accounts"):
        if index["name"] in present_indexes and removable.intersection(index.get("column_names") or []):
            op.drop_index(index["name"], table_name="accounts")
    for column in ("email", "contact", "is_email_verified"):
        if column in removable:
            op.drop_column("accounts", column)


def downgrade():
    raise RuntimeError(
        "Downgrade would discard permanently removed organization contact data. "
        "Restore a database backup if rollback is required."
    )
