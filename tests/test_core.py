import json
from datetime import UTC, datetime

import structlog

from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.paths import active_pdf_path, archive_pdf_path


def test_settings_load_from_env_file(tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "APP_ENV=test",
                "ORG_NAME=Acme Research",
                "CONTACT_EMAIL=sec@example.com",
                f"DATA_DIR={tmp_path / 'data'}",
                f"LOG_DIR={tmp_path / 'logs'}",
                "SEC_RATE_LIMIT=7/s",
                "DAILY_SYNC_HOUR_UTC=3",
                "DAILY_SYNC_MINUTE_UTC=15",
            ]
        ),
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.app_env == "test"
    assert settings.org_name == "Acme Research"
    assert settings.contact_email == "sec@example.com"
    assert settings.sec_rate_limit == "7/s"
    assert settings.daily_sync_hour_utc == 3
    assert settings.daily_sync_minute_utc == 15
    assert settings.sec_headers == {
        "User-Agent": "Acme Research sec@example.com",
        "Accept-Encoding": "gzip, deflate",
    }


def test_pdf_paths_match_prd_layout(tmp_path) -> None:
    assert active_pdf_path("aapl", "10-K", "2024-11-01", data_dir=tmp_path) == (
        tmp_path / "active" / "AAPL" / "10-K" / "2024" / "AAPL_10-K_2024-11-01.pdf"
    )

    archived_at = datetime(2024, 11, 2, 2, 0, 45, tzinfo=UTC)
    assert archive_pdf_path(
        "aapl",
        "10-K",
        "2023-11-02",
        archived_at=archived_at,
        data_dir=tmp_path,
    ) == (
        tmp_path
        / "archive"
        / "AAPL"
        / "10-K"
        / "2023"
        / "AAPL_10-K_2023-11-02_archived_20241102T020045Z.pdf"
    )


def test_configure_logging_writes_json_lines(tmp_path) -> None:
    log_file = configure_logging(service="api", log_dir=tmp_path)

    structlog.get_logger().info(
        "health_check",
        step="health",
        duration_ms=3,
        extra={"status": "ok"},
    )

    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1

    event = json.loads(lines[0])
    assert event["event"] == "health_check"
    assert event["level"] == "info"
    assert event["service"] == "api"
    assert event["step"] == "health"
    assert event["duration_ms"] == 3
    assert event["extra"] == {"status": "ok"}
    assert "timestamp" in event
