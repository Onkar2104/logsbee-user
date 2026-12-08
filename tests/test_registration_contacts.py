import pytest
from pydantic import ValidationError
from schemas.account_schema import AccountRegistrationCreate
from services.organization_name import normalize_organization_name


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


def test_registration_name_validation_uses_normalized_display_and_unique_key():
    data = payload()
    data["name"] = "  Example\u00a0 Legal  "
    result = AccountRegistrationCreate.model_validate(data)
    assert result.name == "Example Legal"
    assert normalize_organization_name("Example  Legal")[1] == normalize_organization_name("example legal")[1]


@pytest.mark.parametrize("name", ["ab", "x" * 151, "Legal\u200bOffice", "Legal\x00Office"])
def test_registration_rejects_invalid_organization_names(name):
    data = payload()
    data["name"] = name
    with pytest.raises(ValidationError):
        AccountRegistrationCreate.model_validate(data)
