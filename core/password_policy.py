"""Local new-password policy; never transmit passwords to a third party."""
from pydantic import SecretStr

# Small conservative baseline, not a comprehensive breached-password corpus.
COMMON = frozenset({
    "password", "password1", "password123", "password123!", "password1234",
    "12345678", "123456789", "1234567890", "qwerty123", "qwertyuiop",
    "abc12345", "letmein123", "admin123", "admin1234", "iloveyou",
    "welcome123", "11111111", "00000000", "87654321", "12345678a",
})

def validate_new_password(password):
    value = password.get_secret_value() if isinstance(password, SecretStr) else password
    if not 8 <= len(value) <= 128:
        raise ValueError("Use 8–128 characters")
    if value.casefold() in COMMON or len(set(value)) == 1:
        raise ValueError("Choose a less common password")
    return password
