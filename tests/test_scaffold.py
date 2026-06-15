import importlib
from pathlib import Path

from fastapi.testclient import TestClient

import app
from app.api.main import create_app
from app.sec.urls import archive_document_url


def test_package_exposes_version() -> None:
    assert app.__version__ == "0.1.0"


def test_core_package_modules_import() -> None:
    module_names = [
        "app.api.main",
        "app.api.routes",
        "app.api.schemas",
        "app.core.config",
        "app.core.logging",
        "app.core.paths",
        "app.db.models",
        "app.db.schema",
        "app.db.session",
        "app.sec.client",
        "app.sec.parsers",
        "app.sec.urls",
        "app.services",
        "app.tasks.celery_app",
        "app.tasks.fetch",
        "app.tasks.delta",
        "app.ui.gradio_app",
    ]
    for module_name in module_names:
        assert importlib.import_module(module_name)


def test_dependency_lock_exists() -> None:
    assert Path("uv.lock").is_file()


def test_create_app_has_scaffold_health_route() -> None:
    fastapi_app = create_app()
    route_paths = set()
    for route in fastapi_app.routes:
        if hasattr(route, "path"):
            route_paths.add(route.path)
        for nested_route in getattr(route, "routes", []):
            if hasattr(nested_route, "path"):
                route_paths.add(nested_route.path)
        for nested_route in getattr(getattr(route, "original_router", None), "routes", []):
            if hasattr(nested_route, "path"):
                route_paths.add(nested_route.path)
    assert "/health" in route_paths


def test_health_endpoint_is_boot_smoke_check() -> None:
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["sqlite"] == "connected"


def test_archive_document_url_matches_sec_pattern() -> None:
    url = archive_document_url("0000320193", "0000320193-24-000123", "aapl-20240928.htm")
    assert (
        url == "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm"
    )
