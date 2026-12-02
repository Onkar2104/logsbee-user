from alembic import context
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

def include_object(obj, name, type_, reflected, compare_to):
    # Keep the existing MySQL-only legacy unique contact index. Do not
    # autogenerate a drop for it; other indexes and constraints are compared.
    if (
        engine.dialect.name == "mysql"
        and type_ == "index"
        and reflected
        and compare_to is None
        and name == "uq_contact"
        and obj.table.name == "accounts"
        and obj.unique
        and [column.name for column in obj.columns] == ["contact"]
    ):
        return False
    return True

def run_migrations():
    if context.is_offline_mode():
        raise RuntimeError("Online migrations are required for legacy schema inspection.")
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata,
                          compare_type=True, compare_server_default=False,
                          include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()

run_migrations()
