import time
from collections.abc import Callable
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.db.models import FilingRecord, TaskGroupStatus
from app.db.repositories import (
    create_sync_history,
    create_task_group,
    get_active_filing_for_ticker,
    get_active_filings,
    get_company_by_ticker,
    update_sync_history,
)
from app.sec.parsers import DeltaFilingMetadata
from app.services.filing_api import DispatchRequest, TaskDispatcher


@dataclass(frozen=True)
class DeltaCheckResult:
    ticker: str
    checked: bool
    new_filing: bool
    accession_number: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class DailySyncResult:
    tickers_checked: int
    new_filings: int
    errors: int
    duration_secs: float


class DeltaSyncService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        sec_client_factory: Callable[[], object],
        dispatcher: TaskDispatcher,
    ) -> None:
        self.session_factory = session_factory
        self.sec_client_factory = sec_client_factory
        self.dispatcher = dispatcher

    def run_daily_sync(self) -> DailySyncResult:
        started = time.perf_counter()
        with self.session_factory() as session:
            sync_history = create_sync_history(session)
            active_filings = get_active_filings(session)
            session.commit()

        results = [self.check_ticker(filing.ticker) for filing in active_filings]
        duration_secs = time.perf_counter() - started

        with self.session_factory() as session:
            sync_history = session.merge(sync_history)
            update_sync_history(
                session,
                sync_history,
                tickers_checked=sum(1 for result in results if result.checked),
                new_filings=sum(1 for result in results if result.new_filing),
                errors=sum(1 for result in results if result.error),
                duration_secs=duration_secs,
            )
            session.commit()

        return DailySyncResult(
            tickers_checked=sum(1 for result in results if result.checked),
            new_filings=sum(1 for result in results if result.new_filing),
            errors=sum(1 for result in results if result.error),
            duration_secs=duration_secs,
        )

    def check_ticker(self, ticker: str) -> DeltaCheckResult:
        try:
            with self.session_factory() as session:
                active_filing = get_active_filing_for_ticker(session, ticker)
                company = get_company_by_ticker(session, ticker)
                if active_filing is None or company is None:
                    return DeltaCheckResult(ticker=ticker.upper(), checked=False, new_filing=False)

                latest = self._fetch_delta(company_name=company.company_name, cik=company.cik)
                if latest is None:
                    return DeltaCheckResult(ticker=ticker.upper(), checked=True, new_filing=False)

                if _is_newer(latest, active_filing):
                    task_group_id = f"delta-{active_filing.ticker}-{uuid4()}"
                    task_group = create_task_group(
                        session,
                        task_group_id=task_group_id,
                        tickers=[active_filing.ticker],
                    )
                    task_group.status = TaskGroupStatus.processing.value
                    session.commit()
                    self.dispatcher.initialize_task_group(task_group_id=task_group_id, total=1)
                    self.dispatcher.dispatch_fetch_10k(
                        DispatchRequest(
                            ticker=active_filing.ticker,
                            cik=active_filing.cik,
                            task_group_id=task_group_id,
                        )
                    )
                    return DeltaCheckResult(
                        ticker=active_filing.ticker,
                        checked=True,
                        new_filing=True,
                        accession_number=latest.accession_number,
                    )
                return DeltaCheckResult(
                    ticker=active_filing.ticker,
                    checked=True,
                    new_filing=False,
                    accession_number=latest.accession_number,
                )
        except Exception as exc:
            return DeltaCheckResult(
                ticker=ticker.upper(),
                checked=True,
                new_filing=False,
                error=f"{type(exc).__name__}: {exc}",
            )

    def _fetch_delta(self, *, company_name: str, cik: str) -> DeltaFilingMetadata | None:
        import asyncio

        async def fetch() -> DeltaFilingMetadata | None:
            async with self.sec_client_factory() as sec_client:
                return await sec_client.fetch_delta_feed(company_name=company_name, cik=cik)

        return asyncio.run(fetch())


def _is_newer(delta: DeltaFilingMetadata, active_filing: FilingRecord) -> bool:
    if delta.filing_date > active_filing.filing_date:
        return True
    return (
        delta.filing_date == active_filing.filing_date
        and delta.accession_number != active_filing.accession_number
    )
