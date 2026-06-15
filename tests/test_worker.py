from datetime import date
from pathlib import Path

import pytest

from app.db.models import FilingStatus, TaskGroupStatus
from app.db.repositories import (
    add_filing_record,
    create_task_group,
    get_active_filing_for_ticker,
    get_filing_by_accession,
    get_task_group,
    upsert_company,
)
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker, session_scope
from app.sec.parsers import FilingMetadata
from app.services.filing_api import DispatchRequest, TaskDispatcher
from app.services.ingestion import Fetch10KPipeline
from app.services.progress import ProgressStore


class FakeProgressStore(ProgressStore):
    def __init__(self) -> None:
        self.completed = 0
        self.failed = 0

    def increment_completed(self, *, task_group_id: str) -> None:
        self.completed += 1

    def increment_failed(self, *, task_group_id: str) -> None:
        self.failed += 1


class FakeSecClient:
    def __init__(
        self, *, filing: FilingMetadata | None, html: bytes = b"<html>10-K</html>"
    ) -> None:
        self.filing = filing
        self.html = html
        self.download_calls = 0

    async def __aenter__(self) -> "FakeSecClient":
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    async def find_latest_10k(self, cik: str) -> FilingMetadata | None:
        return self.filing

    async def download_html(self, url: str) -> bytes:
        self.download_calls += 1
        return self.html


class FakePdfConverter:
    def convert(self, *, html: bytes, source_url: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"%PDF-1.4\n" + html)
        return output_path


@pytest.fixture
def worker_harness(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'worker_test.db'}")
    init_db(engine)
    session_factory = get_sessionmaker(engine)
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        create_task_group(session, task_group_id="group-1", tickers=["AAPL"])
        get_task_group(session, "group-1").status = TaskGroupStatus.processing.value
    return tmp_path, session_factory


@pytest.mark.asyncio
async def test_fetch_pipeline_creates_active_pdf_and_archives_previous(worker_harness) -> None:
    tmp_path, session_factory = worker_harness
    old_pdf = tmp_path / "old.pdf"
    old_pdf.write_bytes(b"%PDF old")
    with session_scope(session_factory) as session:
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2023, 11, 2),
            accession_number="0000320193-23-000077",
            primary_document="aapl-20230930.htm",
            source_url="https://www.sec.gov/old",
            status=FilingStatus.active,
            active_pdf_path=str(old_pdf),
        )

    metadata = FilingMetadata(
        cik="0000320193",
        company_name="Apple Inc.",
        accession_number="0000320193-24-000123",
        filing_date=date(2024, 11, 1),
        form_type="10-K",
        primary_document="aapl-20240928.htm",
        source_url="https://www.sec.gov/new",
    )
    sec_client = FakeSecClient(filing=metadata)
    progress = FakeProgressStore()
    pipeline = Fetch10KPipeline(
        session_factory=session_factory,
        sec_client_factory=lambda: sec_client,
        pdf_converter=FakePdfConverter(),
        progress_store=progress,
        data_dir=tmp_path / "data",
    )

    result = await pipeline.run(
        ticker="AAPL",
        cik="0000320193",
        task_group_id="group-1",
        task_id="task-1",
    )

    assert result.status == FilingStatus.active.value
    assert result.accession_number == "0000320193-24-000123"
    assert result.pdf_path is not None
    assert Path(result.pdf_path).is_file()
    assert progress.completed == 1
    assert progress.failed == 0
    assert sec_client.download_calls == 1

    with session_scope(session_factory) as session:
        active = get_active_filing_for_ticker(session, "AAPL")
        old = get_filing_by_accession(session, "0000320193-23-000077")
        task_group = get_task_group(session, "group-1")

        assert active.accession_number == "0000320193-24-000123"
        assert active.file_size_bytes == Path(result.pdf_path).stat().st_size
        assert old.status == FilingStatus.archived.value
        assert old.active_pdf_path is None
        assert old.archived_pdf_path is not None
        assert Path(old.archived_pdf_path).is_file()
        assert not old_pdf.exists()
        assert task_group.completed == 1
        assert task_group.failed == 0
        assert task_group.status == TaskGroupStatus.completed.value


@pytest.mark.asyncio
async def test_fetch_pipeline_cache_hit_skips_download(worker_harness, tmp_path) -> None:
    _, session_factory = worker_harness
    cached_pdf = tmp_path / "cached.pdf"
    cached_pdf.write_bytes(b"%PDF cached")
    metadata = FilingMetadata(
        cik="0000320193",
        company_name="Apple Inc.",
        accession_number="0000320193-24-000123",
        filing_date=date(2024, 11, 1),
        form_type="10-K",
        primary_document="aapl-20240928.htm",
        source_url="https://www.sec.gov/new",
    )
    with session_scope(session_factory) as session:
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2024, 11, 1),
            accession_number="0000320193-24-000123",
            primary_document="aapl-20240928.htm",
            source_url="https://www.sec.gov/new",
            status=FilingStatus.active,
            active_pdf_path=str(cached_pdf),
        )

    sec_client = FakeSecClient(filing=metadata)
    progress = FakeProgressStore()
    pipeline = Fetch10KPipeline(
        session_factory=session_factory,
        sec_client_factory=lambda: sec_client,
        pdf_converter=FakePdfConverter(),
        progress_store=progress,
        data_dir=tmp_path / "data",
    )

    result = await pipeline.run(ticker="AAPL", cik="0000320193", task_group_id="group-1")

    assert result.cache_hit is True
    assert result.pdf_path == str(cached_pdf)
    assert sec_client.download_calls == 0
    assert progress.completed == 1


@pytest.mark.asyncio
async def test_fetch_pipeline_marks_task_group_failed_when_no_10k(worker_harness) -> None:
    _, session_factory = worker_harness
    progress = FakeProgressStore()
    pipeline = Fetch10KPipeline(
        session_factory=session_factory,
        sec_client_factory=lambda: FakeSecClient(filing=None),
        pdf_converter=FakePdfConverter(),
        progress_store=progress,
    )

    result = await pipeline.run(ticker="AAPL", cik="0000320193", task_group_id="group-1")

    assert result.status == FilingStatus.failed.value
    assert result.error == "No 10-K filing found"
    assert progress.failed == 1
    with session_scope(session_factory) as session:
        task_group = get_task_group(session, "group-1")
        assert task_group.completed == 0
        assert task_group.failed == 1
        assert task_group.status == TaskGroupStatus.failed.value


def test_task_dispatcher_enqueues_celery_task(monkeypatch) -> None:
    calls = []
    initialized = []

    def fake_apply_async(*, kwargs, queue):
        calls.append((kwargs, queue))

    class FakeRedisProgressStore:
        def initialize(self, *, task_group_id: str, total: int) -> None:
            initialized.append((task_group_id, total))

    monkeypatch.setattr("app.tasks.fetch.fetch_10k_task.apply_async", fake_apply_async)
    monkeypatch.setattr("app.services.filing_api.RedisProgressStore", FakeRedisProgressStore)

    dispatcher = TaskDispatcher()
    dispatcher.initialize_task_group(task_group_id="group-1", total=1)
    dispatcher.dispatch_fetch_10k(
        DispatchRequest(ticker="AAPL", cik="0000320193", task_group_id="group-1")
    )

    assert initialized == [("group-1", 1)]
    assert calls == [
        (
            {
                "ticker": "AAPL",
                "cik": "0000320193",
                "task_group_id": "group-1",
            },
            "throttled_api",
        )
    ]
