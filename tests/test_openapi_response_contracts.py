"""Swagger contracts without importing main (which initializes the database)."""
import importlib

from fastapi import FastAPI
from fastapi.routing import APIRoute

ROUTERS = (
    "account", "role", "product", "security", "user", "internal_reminder",
    "employee_invitation", "employee", "verification", "forgot_password",
    "auth", "browser_session",
)


def build_docs(monkeypatch):
    # Router imports initialize an engine, but generating OpenAPI never connects.
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("JWT_SECRET_KEY", "openapi-contract-test-only")
    monkeypatch.setenv("OTP_HASH_SECRET", "openapi-contract-test-only")
    app = FastAPI()
    for name in ROUTERS:
        app.include_router(importlib.import_module(f"routers.{name}_router").router)
    return app


def json_schema(response):
    return response["content"]["application/json"]["schema"]


def test_public_success_and_error_contracts(monkeypatch):
    app = build_docs(monkeypatch)
    spec = app.openapi()
    operation_count = 0
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            operation_count += 1
            responses = operation["responses"]
            status = "409" if operation.get("deprecated") else "201" if "201" in responses else "200"
            assert json_schema(responses[status]), (path, method)
            assert "500" in responses
    assert operation_count >= 62
    assert not any(path.startswith("/api/internal/") for path in spec["paths"])


def test_managed_browser_auth_has_two_distinct_outcomes(monkeypatch):
    spec = build_docs(monkeypatch).openapi()
    login = spec["paths"]["/api/auth/session/password"]["post"]["responses"]
    variants = json_schema(login["200"])["anyOf"]
    assert len(variants) == 2
    assert "Set-Cookie" in login["200"]["headers"]
    for schema in variants:
        fields = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]["properties"]
        assert "refresh_token" not in fields
    assert "verification_required" in login["200"]["content"]["application/json"]["examples"]
    for status in ("429", "422"):
        fields = spec["components"]["schemas"][json_schema(login[status])["$ref"].split("/")[-1]]["properties"]
        assert {"success", "code", "message", "detail", "errors", "request_id"} <= fields.keys()
        if status == "422":
            assert {variant["type"] for variant in fields["detail"]["anyOf"]} == {"string", "array"}
        else:
            assert "error" in fields


def test_profile_and_authorization_account_shapes_are_distinct(monkeypatch):
    spec = build_docs(monkeypatch).openapi()
    schemas = spec["components"]["schemas"]
    assert "address" in schemas["ProfileAccount"]["properties"]
    assert "address" not in schemas["IdentityAccount"]["properties"]
    assert "total_pages" in schemas["Pagination"]["properties"]
    assert "total_pages" not in schemas["SecurityPagination"]["properties"]
    assert set(schemas["ValidationIssue"]["properties"]) == {"type", "loc", "msg"}


def test_legacy_two_factor_routes_are_deprecated_and_conflict_only(monkeypatch):
    spec = build_docs(monkeypatch).openapi()
    for path, method in [
        ("/api/users/me/two-factor/email", "post"),
        ("/api/users/me/two-factor", "delete"),
    ]:
        operation = spec["paths"][path][method]
        assert operation["deprecated"] is True
        assert "409" in operation["responses"]
        assert "200" not in operation["responses"]


def test_untyped_routes_keep_existing_serialization(monkeypatch):
    build_docs(monkeypatch)
    paths = {
        "/api/users/me", "/api/users/authorization-context",
        "/api/employees/", "/api/auth/session/password",
    }
    verified = set()
    for name in ("user", "employee", "browser_session"):
        router = importlib.import_module(f"routers.{name}_router").router
        for route in router.routes:
            if isinstance(route, APIRoute) and route.path in paths:
                assert route.response_model is None
                verified.add(route.path)
    assert verified == paths
