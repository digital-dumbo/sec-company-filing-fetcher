from typing import Any

from app.tasks.celery_app import celery_app


def celery_health() -> dict[str, Any]:
    try:
        inspector = celery_app.control.inspect(timeout=0.5)
        ping_response = inspector.ping() or {}
    except Exception:
        ping_response = {}

    return {
        "workers": "connected" if ping_response else "unavailable",
        "worker_count": len(ping_response),
    }
