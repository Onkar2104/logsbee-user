from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.user_permissions import is_account_admin
from models.account_model import Account
from models.employee_audit_model import audit
from services.account_registration_service import AccountRegistrationService
from services.organization_name import normalize_organization_name


class AccountNameService:
    @staticmethod
    def rename_current_account(db: Session, user, name: str):
        if not is_account_admin(user) or user.account_id is None:
            raise HTTPException(403, "Organization administrator access required.")

        display_name, normalized_name = normalize_organization_name(name)
        account = db.query(Account).filter_by(account_id=user.account_id).with_for_update().one_or_none()
        if account is None or account.is_deleted or not account.is_active:
            raise HTTPException(403, "This account is inactive.")

        if not AccountRegistrationService.organization_name_available(
            db, display_name, exclude_account_id=account.account_id
        ):
            raise HTTPException(409, "Organization name is already registered.")

        previous_name = account.name
        account.name = display_name
        account.normalized_name = normalized_name
        audit(
            db,
            account.account_id,
            user.id,
            None,
            "organization_renamed",
            {"previous_name": previous_name, "new_name": display_name},
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Organization name is already registered.") from None
        db.refresh(account)
        return {"account_id": str(account.account_id), "name": account.name}
