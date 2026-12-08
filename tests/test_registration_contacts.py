import pytest
from pydantic import ValidationError
from models.account_model import Account
from schemas.account_schema import AccountRegistrationCreate


def payload():
    return {
        "name": "Example Legal",
        "admin": {
            "first_name": "Sample",
            "last_name": "Admin",
            "email": "admin@example.invalid",
            "password": "ExampleTest123!",
            "contact": "+91 98765-43210",
        },
    }


@pytest.mark.parametrize("value", [None, "", "   ", "123", "abc1234567", "+91 12345", "+01234567890", 9876543210])
def test_reject_invalid_admin_contact(value):
    data = payload()
    data["admin"]["contact"] = value
    with pytest.raises(ValidationError):
        AccountRegistrationCreate.model_validate(data)


def test_admin_contact_cannot_be_omitted():
    data = payload()
    del data["admin"]["contact"]
    with pytest.raises(ValidationError):
        AccountRegistrationCreate.model_validate(data)


def test_admin_contact_is_normalized():
    result = AccountRegistrationCreate.model_validate(payload())
    assert result.admin.contact == "+919876543210"


def test_international_number():
    data = payload()
    data["admin"]["contact"] = "+44 (20) 7946-0958"
    assert AccountRegistrationCreate.model_validate(data).admin.contact == "+442079460958"


def test_registration_uses_name_and_admin_without_organization_contacts():
    data = payload()
    result = AccountRegistrationCreate.model_validate(data)
    assert result.name == "Example Legal"
    assert not hasattr(result, "email")
    assert not hasattr(result, "contact")
    assert not hasattr(result, "address")


def test_duplicate_organization_names_are_valid():
    first = AccountRegistrationCreate.model_validate(payload())
    second = AccountRegistrationCreate.model_validate(payload())
    assert first.name == second.name
    assert not any(
        any(column.name == "name" for column in constraint.columns)
        for constraint in Account.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    )
    assert not any(index.unique and "name" in index.columns.keys() for index in Account.__table__.indexes)
