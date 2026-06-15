from datetime import UTC, datetime
from pathlib import Path

from app.core.config import settings


def active_pdf_path(
    ticker: str,
    form_type: str,
    filing_date: str,
    data_dir: Path | None = None,
) -> Path:
    ticker = ticker.upper()
    year = filing_date[:4]
    filename = f"{ticker}_{form_type}_{filing_date}.pdf"
    resolved_data_dir = Path(data_dir if data_dir is not None else settings.data_dir)
    return resolved_data_dir / "active" / ticker / form_type / year / filename


def archive_pdf_path(
    ticker: str,
    form_type: str,
    filing_date: str,
    archived_at: datetime | None = None,
    data_dir: Path | None = None,
) -> Path:
    ticker = ticker.upper()
    year = filing_date[:4]
    timestamp = (archived_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"{ticker}_{form_type}_{filing_date}_archived_{timestamp}.pdf"
    resolved_data_dir = Path(data_dir if data_dir is not None else settings.data_dir)
    return resolved_data_dir / "archive" / ticker / form_type / year / filename
