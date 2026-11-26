from sqlalchemy import select

from core.database import SessionLocal
from models.permission_model import Permission


PERMISSIONS = [
    ("users.view", "View users", "View users belonging to the account."),
    ("users.create", "Create users", "Create users in the account."),
    ("users.update", "Update users", "Update users in the account."),
    ("users.delete", "Delete users", "Soft-delete users in the account."),
    ("roles.view", "View roles", "View account roles and their permissions."),
    ("roles.manage", "Manage roles", "Create, update, and delete account roles."),
    ("clients.view", "View clients", "View clients assigned to the user within the account."),
    ("clients.create", "Create clients", "Register clients within the account."),
    ("clients.update", "Update clients", "Update assigned clients within the account."),
    ("clients.assign", "Assign clients", "Manage user assignments for accessible clients within the account."),
    ("clients.archive", "Archive clients", "Archive and restore accessible clients within the account."),
    ("client_files.view", "View supporting files", "View supporting files of assigned clients."),
    ("client_files.upload", "Upload supporting files", "Upload supporting files for assigned clients."),
    ("client_files.manage", "Manage supporting files", "Manage supporting files for assigned clients."),
    ("cases.view", "View cases", "View cases belonging to accessible clients within the account."),
    ("cases.create", "Create cases", "Create cases for accessible clients within the account."),
    ("cases.update", "Update cases", "Update cases belonging to accessible clients within the account."),
    ("cases.archive", "Archive cases", "Archive and restore cases belonging to accessible clients within the account."),
    ("payments.view", "View payments", "View payments within authorized organization scope."),
    ("payments.manage", "Manage fees", "Manage fees within authorized organization scope."),
    ("payments.record", "Record payments", "Record payments within authorized organization scope."),
    ("payments.reverse", "Reverse payments", "Reverse payments within authorized organization scope."),
    ("payments.receipts.view", "View receipts", "View receipts within authorized organization scope."),
    ("payments.receipts.send", "Send receipts", "Send receipts within authorized organization scope."),
    ("payments.reminders.manage", "Manage reminders", "Manage reminders within authorized organization scope."),
    ("payments.expenses.view", "View expenses", "View expenses within authorized organization scope."),
    ("payments.expenses.manage", "Manage expenses", "Manage expenses within authorized organization scope."),
    ("payments.reports.view", "View financial reports", "View financial reports within authorized organization scope."),
]


def seed_permissions() -> None:
    with SessionLocal() as db:
        for code, name, description in PERMISSIONS:
            permission = db.scalar(select(Permission).where(Permission.code == code))
            if permission is None:
                db.add(Permission(code=code, name=name, description=description))
            else:
                permission.name = name
                permission.description = description
        db.commit()
