from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.routes import get_service
from app.db.models import FilingStatus, TaskGroupStatus
from app.db.repositories import add_filing_record, get_task_group, upsert_company
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker, session_scope
from app.services.filing_api import DispatchRequest, FilingApiService, TaskDispatcher


class RecordingDispatcher(TaskDispatcher):
    def __init__(self) -> None:
        self.requests: list[DispatchRequest] = []
        self.initialized_groups: list[tuple[str, int]] = []

    def initialize_task_group(self, *, task_group_id: str, total: int) -> None:
        self.initialized_groups.append((task_group_id, total))

    def dispatch_fetch_10k(self, request: DispatchRequest) -> None:
        self.requests.append(request)


@pytest.fixture
def api_harness(tmp_path) -> Iterator[tuple[TestClient, RecordingDispatcher, object]]:
    engine = get_engine(f"sqlite:///{tmp_path / 'api_test.db'}")
    init_db(engine)
    session_factory = get_sessionmaker(engine)
    dispatcher = RecordingDispatcher()
    app = create_app()

    def override_service() -> Iterator[FilingApiService]:
        session = session_factory()
        try:
            yield FilingApiService(
                session=session,
                dispatcher=dispatcher,
                redis_status_provider=lambda: "connected",
                celery_status_provider=lambda: {
                    "workers": "connected",
                    "worker_count": 1,
                },
            )
        finally:
            session.close()

    app.dependency_overrides[get_service] = override_service

    with TestClient(app) as client:
        yield client, dispatcher, session_factory


def test_health_reports_sqlite_company_and_ticker_counts(api_harness) -> None:
    client, _, session_factory = api_harness
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "sqlite": "connected",
        "redis": "connected",
        "celery": {
            "workers": "connected",
            "worker_count": 1,
        },
        "company_count": 1,
        "ticker_count": 1,
        "bootstrap_complete": True,
    }


def test_fetch_returns_422_for_unknown_tickers(api_harness) -> None:
    client, _, _ = api_harness

    response = client.post("/api/fetch", json={"tickers": ["ZZZZ"]})

    assert response.status_code == 422
    assert "Unknown tickers" in response.json()["detail"]


def test_fetch_logs_unknown_tickers(api_harness, monkeypatch) -> None:
    client, _, _ = api_harness
    events = []

    class Logger:
        def warning(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

    monkeypatch.setattr("app.api.routes.log", Logger())

    response = client.post("/api/fetch", json={"tickers": ["ZZZZ"]})

    assert response.status_code == 422
    assert events == [
        (
            "unknown_tickers_rejected",
            {
                "service": "api",
                "step": "fetch_validation",
                "extra": {"tickers": ["ZZZZ"]},
            },
        )
    ]


def test_fetch_creates_task_group_and_dispatches_known_tickers(api_harness) -> None:
    client, dispatcher, session_factory = api_harness
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        upsert_company(session, cik="0001326801", ticker="META", company_name="Meta Platforms Inc.")

    response = client.post("/api/fetch", json={"tickers": ["aapl", "META", "AAPL"]})

    assert response.status_code == 202
    task_group_id = response.json()["task_group_id"]
    assert response.json()["message"] == (
        "Processing 2 tickers. Poll /api/status/{task_group_id} for updates."
    )
    assert [(request.ticker, request.cik) for request in dispatcher.requests] == [
        ("AAPL", "0000320193"),
        ("META", "0001326801"),
    ]
    assert dispatcher.initialized_groups == [(task_group_id, 2)]

    with session_scope(session_factory) as session:
        task_group = get_task_group(session, task_group_id)
        assert task_group is not None
        assert task_group.status == TaskGroupStatus.processing.value
        assert task_group.total == 2
        assert task_group.tickers == '["AAPL", "META"]'


def test_status_returns_task_group_details(api_harness) -> None:
    client, _, session_factory = api_harness
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        service = FilingApiService(session=session, dispatcher=RecordingDispatcher())
        task_group_id = service.submit_fetch(["AAPL"])
        task_group = get_task_group(session, task_group_id)
        task_group.completed = 1
        task_group.status = TaskGroupStatus.completed.value
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2024, 11, 1),
            accession_number="0000320193-24-000123",
            primary_document="aapl-20240928.htm",
            source_url="https://www.sec.gov/example",
            status=FilingStatus.active,
            task_group_id=task_group_id,
            active_pdf_path="/tmp/aapl.pdf",
        )

    response = client.get(f"/api/status/{task_group_id}")

    assert response.status_code == 200
    assert response.json() == {
        "task_group_id": task_group_id,
        "status": "COMPLETED",
        "total": 1,
        "completed": 1,
        "failed": 0,
        "results": [
            {
                "ticker": "AAPL",
                "status": "ACTIVE",
                "filing_date": "2024-11-01",
                "fiscal_year": "2024",
                "pdf_download_url": "/api/files/AAPL/latest",
                "error": None,
            }
        ],
    }


def test_status_includes_failed_row_when_no_filing_record_exists(api_harness) -> None:
    client, _, session_factory = api_harness
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        service = FilingApiService(session=session, dispatcher=RecordingDispatcher())
        task_group_id = service.submit_fetch(["AAPL"])
        task_group = get_task_group(session, task_group_id)
        task_group.failed = 1
        task_group.status = TaskGroupStatus.failed.value

    response = client.get(f"/api/status/{task_group_id}")

    assert response.status_code == 200
    assert response.json()["results"] == [
        {
            "ticker": "AAPL",
            "status": "FAILED",
            "filing_date": None,
            "fiscal_year": None,
            "pdf_download_url": None,
            "error": "No filing record available for this ticker.",
        }
    ]


def test_status_returns_404_for_unknown_task_group(api_harness) -> None:
    client, _, _ = api_harness

    response = client.get("/api/status/missing")

    assert response.status_code == 404


def test_latest_file_streams_active_pdf(api_harness, tmp_path) -> None:
    client, _, session_factory = api_harness
    pdf_path = tmp_path / "AAPL_10-K_2024-11-01.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 test")
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2024, 11, 1),
            accession_number="0000320193-24-000123",
            primary_document="aapl-20240928.htm",
            source_url="https://www.sec.gov/example",
            status=FilingStatus.active,
            active_pdf_path=str(pdf_path),
        )

    response = client.get("/api/files/aapl/latest")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "AAPL_10-K_2024-11-01.pdf" in response.headers["content-disposition"]
    assert response.content == b"%PDF-1.4 test"


def test_latest_file_returns_404_when_missing(api_harness) -> None:
    client, _, _ = api_harness

    response = client.get("/api/files/AAPL/latest")

    assert response.status_code == 404


def test_file_history_returns_active_and_archived_filings(api_harness) -> None:
    client, _, session_factory = api_harness
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2024, 11, 1),
            accession_number="0000320193-24-000123",
            primary_document="aapl-20240928.htm",
            source_url="https://www.sec.gov/example",
            status=FilingStatus.active,
            active_pdf_path="/tmp/current.pdf",
        )
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2023, 11, 2),
            accession_number="0000320193-23-000077",
            primary_document="aapl-20230930.htm",
            source_url="https://www.sec.gov/example-old",
            status=FilingStatus.archived,
            archived_pdf_path="/tmp/old.pdf",
        )

    response = client.get("/api/files/aapl/history")

    assert response.status_code == 200
    assert response.json() == {
        "ticker": "AAPL",
        "filings": [
            {
                "accession_number": "0000320193-24-000123",
                "filing_date": "2024-11-01",
                "status": "ACTIVE",
                "pdf_url": "/api/files/AAPL/latest",
            },
            {
                "accession_number": "0000320193-23-000077",
                "filing_date": "2023-11-02",
                "status": "ARCHIVED",
                "pdf_url": "/api/files/AAPL/archive/0000320193-23-000077",
            },
        ],
    }
