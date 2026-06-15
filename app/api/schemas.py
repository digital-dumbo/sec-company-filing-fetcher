from datetime import date

from pydantic import BaseModel, Field, field_validator


class FetchRequest(BaseModel):
    tickers: list[str] = Field(min_length=1)

    @field_validator("tickers")
    @classmethod
    def normalize_tickers(cls, tickers: list[str]) -> list[str]:
        normalized = []
        for ticker in tickers:
            cleaned = ticker.strip().upper()
            if cleaned and cleaned not in normalized:
                normalized.append(cleaned)
        if not normalized:
            raise ValueError("At least one ticker is required")
        return normalized


class FetchResponse(BaseModel):
    task_group_id: str
    message: str


class StatusResult(BaseModel):
    ticker: str
    status: str
    filing_date: date | None = None
    fiscal_year: str | None = None
    pdf_download_url: str | None = None
    error: str | None = None


class StatusResponse(BaseModel):
    task_group_id: str
    status: str
    total: int
    completed: int
    failed: int
    results: list[StatusResult]


class FilingHistoryItem(BaseModel):
    accession_number: str
    filing_date: date
    status: str
    pdf_url: str


class FilingHistoryResponse(BaseModel):
    ticker: str
    filings: list[FilingHistoryItem]
