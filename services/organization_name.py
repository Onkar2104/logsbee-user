"""Canonical organization-name rules shared by registration, lookup and rename.

NFKC folds compatibility forms, Unicode whitespace is collapsed, and the
uniqueness key uses Unicode case-folding followed by NFKC. Display names keep
their capitalization while using the same normalized spacing.
"""
import unicodedata


def normalize_organization_name(value: str) -> tuple[str, str]:
    if not isinstance(value, str):
        raise ValueError("Enter a valid organization name.")

    display = " ".join(unicodedata.normalize("NFKC", value).split())
    if not 3 <= len(display) <= 150:
        raise ValueError("Organization name must contain 3 to 150 characters.")

    for char in display:
        category = unicodedata.category(char)
        # Joiners are meaningful in multiple Indic writing systems; other
        # invisible format characters and all controls/surrogates are rejected.
        if category in {"Cc", "Cs", "Cn"} or (category == "Cf" and char not in {"\u200c", "\u200d"}):
            raise ValueError("Organization name contains an unsupported character.")

    key = unicodedata.normalize("NFKC", display.casefold())
    return display, key
