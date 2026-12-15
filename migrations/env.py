from alembic import context
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Column, MetaData, PrimaryKeyConstraint, String, Table, inspect
from sqlalchemy.engine import Connection

from core.database import engine
from models.base import Base
import models.account_model
import models.user_model
import models.user_role_model
import models.permission_model
import models.role_permission_model
import models.product_model
import models.account_product_model
import models.user_product_model
import models.otp_verification_model
import models.password_reset_otp_model
import models.password_history_model
import models.user_settings_model
import models.employee_invitation_model
import models.employee_audit_model
import models.security_model

ALEMBIC_REVISION_LENGTH = 64


def ensure_revision_capacity(
    connection: Connection, migration_context: MigrationContext
) -> None:
    # Upgrade, downgrade and stamp supply a destination. Read-only commands
    # such as current and check must work with legacy version tables as-is.
    if connection.dialect.name not in {"postgresql", "mysql"} or not migration_context.opts.get(
        "destination_rev"
    ):
        return
    name = migration_context.version_table
    schema = migration_context.version_table_schema
    inspector = inspect(connection)
    if not inspector.has_table(name, schema=schema):
        version_table = Table(
            name,
            MetaData(),
            Column("version_num", String(ALEMBIC_REVISION_LENGTH), nullable=False),
            PrimaryKeyConstraint("version_num", name=f"{name}_pkc"),
            schema=schema,
        )
        version_table.create(connection, checkfirst=True)
        return

    column = next(
        column
        for column in inspector.get_columns(name, schema=schema)
        if column["name"] == "version_num"
    )
    existing_type = column["type"]
    if (
        isinstance(existing_type, String)
        and existing_type.length is not None
        and existing_type.length < ALEMBIC_REVISION_LENGTH
    ):
        Operations(migration_context).alter_column(
            name,
            "version_num",
            schema=schema,
            existing_type=existing_type,
            existing_nullable=column["nullable"],
            type_=String(ALEMBIC_REVISION_LENGTH),
        )


def include_object(obj, name, type_, reflected, compare_to):
    return True


def run_migrations():
    if context.is_offline_mode():
        raise RuntimeError(
            "Online migrations are required for legacy schema inspection."
        )
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            compare_type=True,
            compare_server_default=False,
            include_object=include_object,
        )
        with context.begin_transaction():
            # The revision must fit before Alembic records it, including when
            # stamping a legacy database. Keep historical revision IDs intact.
            ensure_revision_capacity(connection, context.get_context())
            context.run_migrations()


run_migrations()
