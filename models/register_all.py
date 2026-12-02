"""Register mapped relationships for scripts without importing main or seeding data."""
from models import (
    account_model, user_model, user_role_model, permission_model,
    role_permission_model, product_model, account_product_model, user_product_model,
    otp_verification_model, password_reset_otp_model, password_history_model,
    user_settings_model, employee_invitation_model, employee_audit_model, security_model,
)
