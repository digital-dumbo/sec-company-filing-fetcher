import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.paths import active_pdf_path, archive_pdf_path
from app.db.models import FilingStatus
from app.db.repositories import (
    get_active_filing_by_accession,
    get_other_active_filings_for_ticker,
    increment_task_group_completed,
    increment_task_group_failed,
    upsert_filing_record,
)
from app.services.pdf import PdfConverter, WeasyPrintPdfConverter
from app.services.progress import ProgressStore

log = structlog.get_logger()


@dataclass(frozen=True)
class Fetch10KResult:
    ticker: str
    task_group_id: str
    status: str
    accession_number: str | None = None
    pdf_path: str | None = None
    error: str | None = None
    cache_hit: bool = False


class Fetch10KPipeline:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        sec_client_factory: Callable[[], object],
        pdf_converter: PdfConverter | None = None,
        progress_store: ProgressStore | None = None,
        data_dir: Path | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.sec_client_factory = sec_client_factory
        self.pdf_converter = pdf_converter or WeasyPrintPdfConverter()
        self.progress_store = progress_store or ProgressStore()
        self.data_dir = Path(data_dir if data_dir is not None else settings.data_dir)

    async def run(
        self,
        *,
        ticker: str,
        cik: str,
        task_group_id: str,
        task_id: str | None = None,
    ) -> Fetch10KResult:
        ticker = ticker.upper()
        task_start = time.perf_counter()
        task_log = log.bind(
            service="worker", ticker=ticker, task_id=task_id, task_group_id=task_group_id
        )
        task_log.info("task_start", step="task_start")

        try:
            filing_metadata = await self._find_latest_10k(cik=cik, task_log=task_log)
            if filing_metadata is None:
                return self._mark_failed(
                    ticker=ticker,
                    task_group_id=task_group_id,
                    error="No 10-K filing found",
                    task_log=task_log,
                )

            with self.session_factory() as session:
                cached = get_active_filing_by_accession(
                    session,
                    ticker=ticker,
                    accession_number=filing_metadata.accession_number,
                )
                if cached and cached.active_pdf_path and Path(cached.active_pdf_path).is_file():
                    cached.task_group_id = task_group_id
                    increment_task_group_completed(session, task_group_id)
                    session.commit()
                    self.progress_store.increment_completed(task_group_id=task_group_id)
                    task_log.info("cache_hit", step="cache_hit")
                    return Fetch10KResult(
                        ticker=ticker,
                        task_group_id=task_group_id,
                        status=FilingStatus.active.value,
                        accession_number=cached.accession_number,
                        pdf_path=cached.active_pdf_path,
                        cache_hit=True,
                    )

                task_log.info("cache_miss", step="cache_miss")
                filing = upsert_filing_record(
                    session,
                    ticker=ticker,
                    cik=filing_metadata.cik,
                    filing_date=filing_metadata.filing_date,
                    accession_number=filing_metadata.accession_number,
                    primary_document=filing_metadata.primary_document,
                    source_url=filing_metadata.source_url,
                    status=FilingStatus.downloading,
                    form_type=filing_metadata.form_type,
                    task_id=task_id,
                    task_group_id=task_group_id,
                )
                session.commit()

            html = await self._download_html(url=filing_metadata.source_url, task_log=task_log)
            pdf_path = active_pdf_path(
                ticker,
                filing_metadata.form_type,
                filing_metadata.filing_date.isoformat(),
                data_dir=self.data_dir,
            )

            t0 = time.perf_counter()
            self.pdf_converter.convert(
                html=html,
                source_url=filing_metadata.source_url,
                output_path=pdf_path,
            )
            task_log.info(
                "pdf_convert",
                step="pdf_convert",
                duration_ms=round((time.perf_counter() - t0) * 1000),
                extra={"pdf_path": str(pdf_path)},
            )

            with self.session_factory() as session:
                filing = session.merge(filing)
                filing.status = FilingStatus.converting.value
                self._archive_previous_active_filings(
                    session=session,
                    ticker=ticker,
                    accession_number=filing_metadata.accession_number,
                    task_log=task_log,
                )
                filing.status = FilingStatus.active.value
                filing.active_pdf_path = str(pdf_path)
                filing.file_size_bytes = pdf_path.stat().st_size
                increment_task_group_completed(session, task_group_id)
                session.commit()

            self.progress_store.increment_completed(task_group_id=task_group_id)
            task_log.info(
                "task_complete",
                step="task_complete",
                duration_ms=round((time.perf_counter() - task_start) * 1000),
            )
            return Fetch10KResult(
                ticker=ticker,
                task_group_id=task_group_id,
                status=FilingStatus.active.value,
                accession_number=filing_metadata.accession_number,
                pdf_path=str(pdf_path),
            )
        except Exception as exc:
            return self._mark_failed(
                ticker=ticker,
                task_group_id=task_group_id,
                error=f"{type(exc).__name__}: {exc}",
                task_log=task_log,
            )

    async def _find_latest_10k(self, *, cik: str, task_log: structlog.BoundLogger) -> object | None:
        t0 = time.perf_counter()
        async with self.sec_client_factory() as sec_client:
            filing_metadata = await sec_client.find_latest_10k(cik)
        task_log.info(
            "submissions_fetch",
            step="submissions_fetch",
            duration_ms=round((time.perf_counter() - t0) * 1000),
            extra={"accession_number": getattr(filing_metadata, "accession_number", None)},
        )
        return filing_metadata

    async def _download_html(self, *, url: str, task_log: structlog.BoundLogger) -> bytes:
        t0 = time.perf_counter()
        async with self.sec_client_factory() as sec_client:
            html = await sec_client.download_html(url)
        task_log.info(
            "html_download",
            step="html_download",
            duration_ms=round((time.perf_counter() - t0) * 1000),
            extra={"bytes": len(html), "url": url},
        )
        return html

    def _archive_previous_active_filings(
        self,
        *,
        session: Session,
        ticker: str,
        accession_number: str,
        task_log: structlog.BoundLogger,
    ) -> None:
        for old_filing in get_other_active_filings_for_ticker(
            session,
            ticker=ticker,
            accession_number=accession_number,
        ):
            if old_filing.active_pdf_path is None:
                continue
            old_path = Path(old_filing.active_pdf_path)
            if not old_path.exists():
                old_filing.status = FilingStatus.archived.value
                old_filing.archived_pdf_path = None
                old_filing.active_pdf_path = None
                continue
            t0 = time.perf_counter()
            new_path = archive_pdf_path(
                ticker,
                old_filing.form_type,
                old_filing.filing_date.isoformat(),
                data_dir=self.data_dir,
            )
            new_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old_path), new_path)
            old_filing.status = FilingStatus.archived.value
            old_filing.archived_pdf_path = str(new_path)
            old_filing.active_pdf_path = None
            task_log.info(
                "archival_move",
                step="archival_move",
                duration_ms=round((time.perf_counter() - t0) * 1000),
                extra={"archived_pdf_path": str(new_path)},
            )

    def _mark_failed(
        self,
        *,
        ticker: str,
        task_group_id: str,
        error: str,
        task_log: structlog.BoundLogger,
    ) -> Fetch10KResult:
        with self.session_factory() as session:
            increment_task_group_failed(session, task_group_id)
            session.commit()
        self.progress_store.increment_failed(task_group_id=task_group_id)
        task_log.error("task_failed", step="task_failed", error=error)
        return Fetch10KResult(
            ticker=ticker,
            task_group_id=task_group_id,
            status=FilingStatus.failed.value,
            error=error,
        )
