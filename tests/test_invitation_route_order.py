"""Guard invitation route precedence without importing main or opening a database."""
import ast
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def test_invitation_route_precedes_employee_details():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    order = [
        node.value.args[0].id
        for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "app"
        and node.value.func.attr == "include_router"
        and node.value.args
        and isinstance(node.value.args[0], ast.Name)
    ]
    # Reproduce the two competing routes, using the application's actual
    # registration order. Stub handlers avoid database and email side effects.
    employees = APIRouter(prefix="/api/employees")
    invitations = APIRouter(prefix="/api/employees/invite")

    @employees.get("/{employee_id}")
    def details(employee_id: UUID):
        return {"employee_id": str(employee_id)}

    @invitations.get("")
    def invite_list(page: int = 1, page_size: int = 10):
        return {"page": page, "page_size": page_size}

    routers = {
        "employee_router": employees,
        "employee_invitation_router": invitations,
    }
    assert all(name in order for name in routers)
    app = FastAPI()
    for name in order:
        if name in routers:
            app.include_router(routers[name])

    with TestClient(app) as client:
        response = client.get("/api/employees/invite?page=1&page_size=10")
        assert response.status_code == 200, response.text
        assert response.json() == {"page": 1, "page_size": 10}
        employee_id = "12345678-1234-1234-1234-123456789abc"
        response = client.get("/api/employees/" + employee_id)
        assert response.status_code == 200, response.text
        assert response.json() == {"employee_id": employee_id}
