from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Date, DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class FilingStatus(StrEnum):
    pending = "PENDING"
    downloading = "DOWNLOADING"
    converting = "CONVERTING"
    active = "ACTIVE"
    archived = "ARCHIVED"
    failed = "FAILED"


class TaskGroupStatus(StrEnum):
    pending = "PENDING"
    processing = "PROCESSING"
    completed = "COMPLETED"
    partial_failure = "PARTIAL_FAILURE"
    failed = "FAILED"


class CompanyMetadata(Base):
    __tablename__ = "company_metadata"
    __table_args__ = (
        Index("idx_company_ticker", "ticker"),
        Index("idx_company_cik", "cik"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cik: Mapped[str] = mapped_column(String, nullable=False)
    ticker: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    company_name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
        nullable=False,
    )


class FilingRecord(Base):
    __tablename__ = "filing_records"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','DOWNLOADING','CONVERTING','ACTIVE','ARCHIVED','FAILED')",
            name="ck_filing_records_status",
        ),
        Index("idx_filing_ticker", "ticker"),
        Index("idx_filing_status", "status"),
        Index("idx_filing_group", "task_group_id"),
        Index("idx_filing_date", "filing_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String, nullable=False)
    cik: Mapped[str] = mapped_column(String, nullable=False)
    form_type: Mapped[str] = mapped_column(String, nullable=False, default="10-K")
    filing_date: Mapped[date] = mapped_column(Date, nullable=False)
    fiscal_year_end: Mapped[date | None] = mapped_column(Date)
    accession_number: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    primary_document: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    active_pdf_path: Mapped[str | None] = mapped_column(Text)
    archived_pdf_path: Mapped[str | None] = mapped_column(Text)
    file_size_bytes: Mapped[int | None] = mapped_column(Integer)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(String)
    task_group_id: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
        nullable=False,
    )


class TaskGroup(Base):
    __tablename__ = "task_groups"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','COMPLETED','PARTIAL_FAILURE','FAILED')",
            name="ck_task_groups_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_group_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    tickers: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    completed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(
        String,
        default=TaskGroupStatus.pending.value,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SyncHistory(Base):
    __tablename__ = "sync_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    tickers_checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_filings: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    errors: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_secs: Mapped[float | None]
    notes: Mapped[str | None] = mapped_column(Text)
