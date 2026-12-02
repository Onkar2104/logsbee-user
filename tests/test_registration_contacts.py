import pytest
from pydantic import ValidationError
from schemas.account_schema import AccountCreate, AccountRegistrationCreate


def payload():
    return {
        "name": "Example Legal",
        "email": "office@example.invalid",
        "contact": "98765 43210",
        "admin": {
            "first_name": "Sample",
            "last_name": "Admin",
            "email": "admin@example.invalid",
            "password": "ExampleTest123!",
            "contact": "+91 98765-43210",
        },
    }


@pytest.mark.parametrize("owner", ["organization", "admin"])
@pytest.mark.parametrize("value", [None, "", "   ", "123", "abc1234567", "+91 12345", "+01234567890", 9876543210])
def test_reject_invalid_contact(owner, value):
    data = payload()
    target = data if owner == "organization" else data["admin"]
    target["contact"] = value
    with pytest.raises(ValidationError):
        AccountRegistrationCreate.model_validate(data)


@pytest.mark.parametrize("owner", ["organization", "admin"])
def test_contact_cannot_be_omitted(owner):
    data = payload()
    target = data if owner == "organization" else data["admin"]
    del target["contact"]
    with pytest.raises(ValidationError):
        AccountRegistrationCreate.model_validate(data)


def test_same_number_allowed_and_normalized():
    result = AccountRegistrationCreate.model_validate(payload())
    assert result.contact == result.admin.contact == "+919876543210"


def test_international_number():
    data = payload()
    data["admin"]["contact"] = "+44 (20) 7946-0958"
    assert AccountRegistrationCreate.model_validate(data).admin.contact == "+442079460958"


def test_legacy_account_creation_still_accepts_missing_contacts():
    data = payload()
    del data["contact"]
    del data["admin"]["contact"]
    result = AccountCreate.model_validate(data)
    assert result.contact is None
    assert result.admin.contact is None
