import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from app.api.schemas import (
    FilingHistoryItem,
    FilingHistoryResponse,
    StatusResponse,
    StatusResult,
)
from app.db.models import FilingRecord, FilingStatus, TaskGroup, TaskGroupStatus
from app.db.repositories import (
    count_companies,
    count_tickers,
    create_task_group,
    get_active_filing_for_ticker,
    get_company_by_ticker,
    get_filings_for_task_group,
    get_filings_for_ticker_history,
    get_task_group,
)
from app.services.celery_health import celery_health
from app.services.progress import RedisProgressStore


@dataclass(frozen=True)
class DispatchRequest:
    ticker: str
    cik: str
    task_group_id: str


class TaskDispatcher:
    def initialize_task_group(self, *, task_group_id: str, total: int) -> None:
        RedisProgressStore().initialize(task_group_id=task_group_id, total=total)

    def dispatch_fetch_10k(self, request: DispatchRequest) -> None:
        from app.tasks.fetch import fetch_10k_task

        fetch_10k_task.apply_async(
            kwargs={
                "ticker": request.ticker,
                "cik": request.cik,
                "task_group_id": request.task_group_id,
            },
            queue="throttled_api",
        )


class UnknownTickersError(ValueError):
    def __init__(self, tickers: list[str]) -> None:
        self.tickers = tickers
        super().__init__(f"Unknown tickers: {tickers}")


class FilingApiService:
    def __init__(
        self,
        *,
        session: Session,
        dispatcher: TaskDispatcher,
        redis_status_provider: Callable[[], str] | None = None,
        celery_status_provider: Callable[[], dict[str, object]] | None = None,
    ) -> None:
        self.session = session
        self.dispatcher = dispatcher
        self.redis_status_provider = redis_status_provider or _redis_status
        self.celery_status_provider = celery_status_provider or celery_health

    def health(self) -> dict[str, object]:
        company_count = count_companies(self.session)
        ticker_count = count_tickers(self.session)
        return {
            "status": "ok",
            "sqlite": "connected",
            "redis": self.redis_status_provider(),
            "celery": self.celery_status_provider(),
            "company_count": company_count,
            "ticker_count": ticker_count,
            "bootstrap_complete": company_count > 0,
        }

    def submit_fetch(self, tickers: list[str]) -> str:
        companies = {ticker: get_company_by_ticker(self.session, ticker) for ticker in tickers}
        unknown_tickers = [ticker for ticker, company in companies.items() if company is None]
        if unknown_tickers:
            raise UnknownTickersError(unknown_tickers)

        task_group_id = str(uuid4())
        task_group = create_task_group(
            self.session,
            task_group_id=task_group_id,
            tickers=tickers,
        )
        task_group.status = TaskGroupStatus.processing.value
        self.session.commit()

        self.dispatcher.initialize_task_group(task_group_id=task_group_id, total=len(tickers))
        for ticker in tickers:
            company = companies[ticker]
            self.dispatcher.dispatch_fetch_10k(
                DispatchRequest(ticker=ticker, cik=company.cik, task_group_id=task_group_id)
            )

        return task_group_id

    def get_status(self, task_group_id: str) -> StatusResponse | None:
        task_group = get_task_group(self.session, task_group_id)
        if task_group is None:
            return None

        filings = get_filings_for_task_group(self.session, task_group_id)
        results = [_status_result_from_filing(filing) for filing in filings]
        results.extend(_missing_status_results(task_group, filings))
        return StatusResponse(
            task_group_id=task_group.task_group_id,
            status=task_group.status,
            total=task_group.total,
            completed=task_group.completed,
            failed=task_group.failed,
            results=results,
        )

    def get_latest_pdf_path(self, ticker: str) -> tuple[FilingRecord, Path] | None:
        filing = get_active_filing_for_ticker(self.session, ticker)
        if filing is None or filing.active_pdf_path is None:
            return None
        path = Path(filing.active_pdf_path)
        if not path.is_file():
            return None
        return filing, path

    def get_history(self, ticker: str) -> FilingHistoryResponse:
        filings = get_filings_for_ticker_history(self.session, ticker)
        return FilingHistoryResponse(
            ticker=ticker.upper(),
            filings=[_history_item_from_filing(filing) for filing in filings],
        )


def _status_result_from_filing(filing: FilingRecord) -> StatusResult:
    return StatusResult(
        ticker=filing.ticker,
        status=filing.status,
        filing_date=filing.filing_date,
        fiscal_year=str(filing.filing_date.year) if filing.filing_date else None,
        pdf_download_url=(
            f"/api/files/{filing.ticker}/latest"
            if filing.status == FilingStatus.active.value and filing.active_pdf_path
            else None
        ),
        error=filing.last_error,
    )


def _history_item_from_filing(filing: FilingRecord) -> FilingHistoryItem:
    if filing.status == FilingStatus.active.value:
        pdf_url = f"/api/files/{filing.ticker}/latest"
    else:
        pdf_url = f"/api/files/{filing.ticker}/archive/{filing.accession_number}"
    return FilingHistoryItem(
        accession_number=filing.accession_number,
        filing_date=filing.filing_date,
        status=filing.status,
        pdf_url=pdf_url,
    )


def _missing_status_results(
    task_group: TaskGroup,
    filings: list[FilingRecord],
) -> list[StatusResult]:
    seen_tickers = {filing.ticker for filing in filings}
    try:
        requested_tickers = json.loads(task_group.tickers)
    except json.JSONDecodeError:
        requested_tickers = []

    status = "FAILED" if task_group.status in {"FAILED", "PARTIAL_FAILURE"} else "PENDING"
    error = (
        "No filing record available for this ticker."
        if status == "FAILED"
        else "Waiting for worker result."
    )
    return [
        StatusResult(ticker=ticker, status=status, error=error)
        for ticker in requested_tickers
        if ticker not in seen_tickers
    ]


def _redis_status() -> str:
    return RedisProgressStore().health_status()
