import json
from collections.abc import Sequence
from datetime import date

from sqlalchemy import Select, func, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.db.models import (
    CompanyMetadata,
    FilingRecord,
    FilingStatus,
    SyncHistory,
    TaskGroup,
    TaskGroupStatus,
)


def upsert_company(
    session: Session,
    *,
    cik: str,
    ticker: str,
    company_name: str,
) -> CompanyMetadata:
    normalized_ticker = ticker.upper()
    statement = (
        insert(CompanyMetadata)
        .values(cik=cik, ticker=normalized_ticker, company_name=company_name)
        .on_conflict_do_update(
            index_elements=[CompanyMetadata.ticker],
            set_={
                "cik": cik,
                "ticker": normalized_ticker,
                "company_name": company_name,
                "updated_at": func.current_timestamp(),
            },
        )
    )
    session.execute(statement)
    return session.execute(
        select(CompanyMetadata).where(CompanyMetadata.ticker == normalized_ticker)
    ).scalar_one()


def get_company_by_ticker(session: Session, ticker: str) -> CompanyMetadata | None:
    return session.execute(
        select(CompanyMetadata).where(CompanyMetadata.ticker == ticker.upper())
    ).scalar_one_or_none()


def create_task_group(
    session: Session,
    *,
    task_group_id: str,
    tickers: Sequence[str],
) -> TaskGroup:
    normalized_tickers = [ticker.upper() for ticker in tickers]
    task_group = TaskGroup(
        task_group_id=task_group_id,
        tickers=json.dumps(normalized_tickers),
        total=len(normalized_tickers),
        status=TaskGroupStatus.pending.value,
    )
    session.add(task_group)
    session.flush()
    return task_group


def add_filing_record(
    session: Session,
    *,
    ticker: str,
    cik: str,
    filing_date: date,
    accession_number: str,
    primary_document: str,
    source_url: str,
    status: FilingStatus = FilingStatus.pending,
    form_type: str = "10-K",
    task_group_id: str | None = None,
    active_pdf_path: str | None = None,
    archived_pdf_path: str | None = None,
    file_size_bytes: int | None = None,
    last_error: str | None = None,
) -> FilingRecord:
    filing = FilingRecord(
        ticker=ticker.upper(),
        cik=cik,
        form_type=form_type,
        filing_date=filing_date,
        accession_number=accession_number,
        primary_document=primary_document,
        source_url=source_url,
        status=status.value,
        task_group_id=task_group_id,
        active_pdf_path=active_pdf_path,
        archived_pdf_path=archived_pdf_path,
        file_size_bytes=file_size_bytes,
        last_error=last_error,
    )
    session.add(filing)
    session.flush()
    return filing


def upsert_filing_record(
    session: Session,
    *,
    ticker: str,
    cik: str,
    filing_date: date,
    accession_number: str,
    primary_document: str,
    source_url: str,
    status: FilingStatus,
    form_type: str = "10-K",
    task_id: str | None = None,
    task_group_id: str | None = None,
) -> FilingRecord:
    filing = get_filing_by_accession(session, accession_number)
    if filing is None:
        return add_filing_record(
            session,
            ticker=ticker,
            cik=cik,
            filing_date=filing_date,
            accession_number=accession_number,
            primary_document=primary_document,
            source_url=source_url,
            status=status,
            form_type=form_type,
            task_group_id=task_group_id,
        )

    filing.ticker = ticker.upper()
    filing.cik = cik
    filing.form_type = form_type
    filing.filing_date = filing_date
    filing.accession_number = accession_number
    filing.primary_document = primary_document
    filing.source_url = source_url
    filing.status = status.value
    filing.task_id = task_id
    filing.task_group_id = task_group_id
    filing.last_error = None
    session.flush()
    return filing


def get_filing_by_accession(session: Session, accession_number: str) -> FilingRecord | None:
    return session.execute(
        select(FilingRecord).where(FilingRecord.accession_number == accession_number)
    ).scalar_one_or_none()


def get_active_filing_for_ticker(session: Session, ticker: str) -> FilingRecord | None:
    return session.execute(
        _active_filing_select().where(FilingRecord.ticker == ticker.upper())
    ).scalar_one_or_none()


def get_active_filings(session: Session) -> list[FilingRecord]:
    return list(session.scalars(_active_filing_select().order_by(FilingRecord.ticker)))


def get_active_filing_by_accession(
    session: Session,
    *,
    ticker: str,
    accession_number: str,
) -> FilingRecord | None:
    return session.execute(
        _active_filing_select().where(
            FilingRecord.ticker == ticker.upper(),
            FilingRecord.accession_number == accession_number,
        )
    ).scalar_one_or_none()


def get_other_active_filings_for_ticker(
    session: Session,
    *,
    ticker: str,
    accession_number: str,
) -> list[FilingRecord]:
    return list(
        session.scalars(
            _active_filing_select().where(
                FilingRecord.ticker == ticker.upper(),
                FilingRecord.accession_number != accession_number,
            )
        )
    )


def get_filings_for_task_group(session: Session, task_group_id: str) -> list[FilingRecord]:
    return list(
        session.scalars(
            select(FilingRecord)
            .where(FilingRecord.task_group_id == task_group_id)
            .order_by(FilingRecord.ticker, FilingRecord.filing_date.desc())
        )
    )


def get_filings_for_ticker_history(session: Session, ticker: str) -> list[FilingRecord]:
    return list(
        session.scalars(
            select(FilingRecord)
            .where(
                FilingRecord.ticker == ticker.upper(),
                FilingRecord.status.in_([FilingStatus.active.value, FilingStatus.archived.value]),
            )
            .order_by(FilingRecord.filing_date.desc())
        )
    )


def get_task_group(session: Session, task_group_id: str) -> TaskGroup | None:
    return session.execute(
        select(TaskGroup).where(TaskGroup.task_group_id == task_group_id)
    ).scalar_one_or_none()


def count_companies(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(CompanyMetadata)) or 0


def count_tickers(session: Session) -> int:
    return session.scalar(select(func.count(CompanyMetadata.ticker))) or 0


def create_sync_history(session: Session) -> SyncHistory:
    sync_history = SyncHistory()
    session.add(sync_history)
    session.flush()
    return sync_history


def update_sync_history(
    session: Session,
    sync_history: SyncHistory,
    *,
    tickers_checked: int,
    new_filings: int,
    errors: int,
    duration_secs: float,
    notes: str | None = None,
) -> SyncHistory:
    sync_history.tickers_checked = tickers_checked
    sync_history.new_filings = new_filings
    sync_history.errors = errors
    sync_history.duration_secs = duration_secs
    sync_history.notes = notes
    session.flush()
    return sync_history


def increment_task_group_completed(session: Session, task_group_id: str) -> None:
    task_group = get_task_group(session, task_group_id)
    if task_group is None:
        return
    task_group.completed += 1
    _refresh_task_group_status(task_group)
    session.flush()


def increment_task_group_failed(session: Session, task_group_id: str) -> None:
    task_group = get_task_group(session, task_group_id)
    if task_group is None:
        return
    task_group.failed += 1
    _refresh_task_group_status(task_group)
    session.flush()


def search_filings(session: Session, query: str) -> list[FilingRecord]:
    statement = text(
        """
        SELECT r.*
        FROM filing_records AS r
        JOIN filing_search AS fs ON r.id = fs.rowid
        WHERE filing_search MATCH :query
        ORDER BY r.filing_date DESC
        """
    ).columns(*FilingRecord.__table__.columns)
    return list(session.scalars(select(FilingRecord).from_statement(statement).params(query=query)))


def _active_filing_select() -> Select[tuple[FilingRecord]]:
    return select(FilingRecord).where(FilingRecord.status == FilingStatus.active.value)


def _refresh_task_group_status(task_group: TaskGroup) -> None:
    finished = task_group.completed + task_group.failed
    if finished < task_group.total:
        task_group.status = TaskGroupStatus.processing.value
    elif task_group.failed == 0:
        task_group.status = TaskGroupStatus.completed.value
    elif task_group.completed > 0:
        task_group.status = TaskGroupStatus.partial_failure.value
    else:
        task_group.status = TaskGroupStatus.failed.value
