"""Metadata for documented HTTP responses, with no runtime error-handler changes."""
from schemas.response_schema import ErrorResponse, RateLimitResponse, ValidationErrorResponse

ERRORS = {
    400: ("Invalid request", "Check the submitted information."),
    401: ("Authentication required or invalid credentials", "Invalid email or password"),
    403: ("Access forbidden", "You do not have permission to perform this action."),
    404: ("Resource not found", "Resource not found."),
    409: ("Conflict or unsupported operation", "The operation conflicts with the current resource state."),
    410: ("Expired registration", "Registration expired. Start a new registration."),
    429: ("Rate limit or verification cooldown", "Too many verification code requests. Try again later"),
    502: ("Email submission failed or could not be confirmed", "Could not confirm verification email submission"),
    503: ("Service temporarily unavailable", "Service temporarily unavailable."),
}


def api_responses(*statuses: int, success=None, description="Successful response", examples=None, cookie=False, success_status=200):
    """Document current response shapes, without adding response validation or changing serialization."""
    responses = {
        500: {
            "description": "Unexpected server error; an unhandled failure may return plain text.",
            "model": ErrorResponse,
            "content": {"text/plain": {"schema": {"type": "string"}, "example": "Internal Server Error"}},
        },
    }
    if success is not None or examples is not None or cookie:
        response = {"description": description}
        if success is not None:
            response["model"] = success
        if examples is not None:
            response["content"] = {"application/json": {"examples": examples}}
        if cookie:
            response["headers"] = {
                "Set-Cookie": {"description": "Refresh cookie set or cleared when applicable; HttpOnly, SameSite=Lax, Secure in production. No refresh secret in JSON.", "schema": {"type": "string"}},
                "Cache-Control": {"description": "no-store for cookie/token responses.", "schema": {"type": "string"}},
            }
        responses[success_status] = response

    for status in statuses:
        if status == 422:
            responses[status] = {
                "description": "Invalid fields or business validation failure.",
                "model": ValidationErrorResponse | ErrorResponse,
                "content": {"application/json": {"examples": {
                    "fields": {"summary": "Field validation", "value": {"detail": [{"type": "missing", "loc": ["body", "email"], "msg": "Field required"}]}},
                    "business": {"summary": "Business validation", "value": {"detail": "Enter a valid organization name."}},
                }}},
            }
        elif status == 429:
            responses[status] = {
                "description": ERRORS[status][0],
                "model": ErrorResponse | RateLimitResponse,
                "content": {"application/json": {"examples": {
                    "cooldown": {"summary": "Verification cooldown", "value": {"detail": ERRORS[status][1]}},
                    "rate_limit": {"summary": "Request rate limit", "value": {"error": "Rate limit exceeded: 5 per 1 minute"}},
                }}},
            }
        else:
            label, detail = ERRORS[status]
            responses[status] = {
                "description": label,
                "model": ErrorResponse,
                "content": {"application/json": {"example": {"detail": detail}}},
            }
    return responses


LEGACY_LOGIN_EXAMPLES = {
    "authenticated": {"summary": "Signed in", "value": {
        "requires_2fa": False, "access_token": "<access-token>", "refresh_token": "<refresh-token>",
        "challenge_id": None, "message": None, "token_type": "bearer",
    }},
    "verification_required": {"summary": "Email verification code required", "value": {
        "requires_2fa": True, "access_token": None, "refresh_token": None,
        "challenge_id": "12345678-1234-1234-1234-123456789abc",
        "message": "OTP sent to your registered email address", "token_type": "bearer",
    }},
}

BROWSER_TOKEN_EXAMPLE = {
    "authenticated": {"summary": "Signed in", "value": {
        "requires_2fa": False, "access_token": "<access-token>", "token_type": "bearer",
    }},
}
BROWSER_LOGIN_EXAMPLES = {
    **BROWSER_TOKEN_EXAMPLE,
    "verification_required": {"summary": "Email verification code required", "value": {
        "requires_2fa": True, "challenge_id": "12345678-1234-1234-1234-123456789abc",
        "message": "OTP sent to your registered email address",
        "resend_cooldown_seconds": 60, "expires_in_seconds": 300,
    }},
}
