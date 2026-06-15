from collections.abc import Iterator
from datetime import date

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db.models import FilingStatus, SyncHistory, TaskGroupStatus
from app.db.repositories import (
    add_filing_record,
    get_task_group,
    upsert_company,
)
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker, session_scope
from app.sec.client import SECClient
from app.sec.parsers import DeltaFilingMetadata, parse_delta_feed
from app.sec.urls import browse_edgar_delta_url
from app.services.delta import DeltaSyncService
from app.services.filing_api import DispatchRequest, TaskDispatcher


class RecordingDispatcher(TaskDispatcher):
    def __init__(self) -> None:
        self.initialized_groups: list[tuple[str, int]] = []
        self.requests: list[DispatchRequest] = []

    def initialize_task_group(self, *, task_group_id: str, total: int) -> None:
        self.initialized_groups.append((task_group_id, total))

    def dispatch_fetch_10k(self, request: DispatchRequest) -> None:
        self.requests.append(request)


class FakeDeltaSecClient:
    def __init__(self, latest: DeltaFilingMetadata | None) -> None:
        self.latest = latest

    async def __aenter__(self) -> "FakeDeltaSecClient":
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    async def fetch_delta_feed(self, *, company_name: str, cik: str) -> DeltaFilingMetadata | None:
        return self.latest


@pytest.fixture
def delta_harness(tmp_path) -> Iterator[tuple[object, RecordingDispatcher]]:
    engine = get_engine(f"sqlite:///{tmp_path / 'delta_test.db'}")
    init_db(engine)
    session_factory = get_sessionmaker(engine)
    dispatcher = RecordingDispatcher()
    with session_scope(session_factory) as session:
        upsert_company(session, cik="0000320193", ticker="AAPL", company_name="Apple Inc.")
        add_filing_record(
            session,
            ticker="AAPL",
            cik="0000320193",
            filing_date=date(2023, 11, 2),
            accession_number="0000320193-23-000077",
            primary_document="aapl-20230930.htm",
            source_url="https://www.sec.gov/old",
            status=FilingStatus.active,
            active_pdf_path="/tmp/current.pdf",
        )
    yield session_factory, dispatcher


def test_browse_edgar_delta_url_encodes_prd_query() -> None:
    url = browse_edgar_delta_url(company_name="Apple Inc.", cik="0000320193")

    assert url.startswith("https://www.sec.gov/cgi-bin/browse-edgar?")
    assert "company=Apple+Inc." in url
    assert "CIK=0000320193" in url
    assert "type=10-K" in url
    assert "owner=only" in url
    assert "count=1" in url
    assert "action=getcurrent" in url


def test_parse_delta_feed_extracts_accession_and_date() -> None:
    parsed = parse_delta_feed(
        """
        <html>
          <a href="/Archives/edgar/data/320193/000032019324000123/">10-K</a>
          <td>0000320193-24-000123</td>
          <td>2024-11-01</td>
        </html>
        """
    )

    assert parsed == DeltaFilingMetadata(
        accession_number="0000320193-24-000123",
        filing_date=date(2024, 11, 1),
    )


def test_parse_delta_feed_returns_none_when_required_fields_missing() -> None:
    assert parse_delta_feed("<html>No filings</html>") is None


@pytest.mark.asyncio
@respx.mock
async def test_sec_client_fetches_and_parses_delta_feed() -> None:
    url = browse_edgar_delta_url(company_name="Apple Inc.", cik="0000320193")
    respx.get(url).mock(
        return_value=httpx.Response(
            200,
            text="<td>0000320193-24-000123</td><td>2024-11-01</td>",
        )
    )

    async with SECClient() as client:
        parsed = await client.fetch_delta_feed(company_name="Apple Inc.", cik="0000320193")

    assert parsed == DeltaFilingMetadata(
        accession_number="0000320193-24-000123",
        filing_date=date(2024, 11, 1),
    )


def test_delta_check_dispatches_fetch_for_newer_filing(delta_harness) -> None:
    session_factory, dispatcher = delta_harness
    service = DeltaSyncService(
        session_factory=session_factory,
        sec_client_factory=lambda: FakeDeltaSecClient(
            DeltaFilingMetadata(
                accession_number="0000320193-24-000123",
                filing_date=date(2024, 11, 1),
            )
        ),
        dispatcher=dispatcher,
    )

    result = service.check_ticker("aapl")

    assert result.checked is True
    assert result.new_filing is True
    assert result.accession_number == "0000320193-24-000123"
    assert len(dispatcher.initialized_groups) == 1
    task_group_id, total = dispatcher.initialized_groups[0]
    assert task_group_id.startswith("delta-AAPL-")
    assert total == 1
    assert dispatcher.requests == [
        DispatchRequest(ticker="AAPL", cik="0000320193", task_group_id=task_group_id)
    ]
    with session_scope(session_factory) as session:
        task_group = get_task_group(session, task_group_id)
        assert task_group is not None
        assert task_group.status == TaskGroupStatus.processing.value
        assert task_group.total == 1


def test_delta_check_does_not_dispatch_for_older_or_same_filing(delta_harness) -> None:
    session_factory, dispatcher = delta_harness
    service = DeltaSyncService(
        session_factory=session_factory,
        sec_client_factory=lambda: FakeDeltaSecClient(
            DeltaFilingMetadata(
                accession_number="0000320193-23-000077",
                filing_date=date(2023, 11, 2),
            )
        ),
        dispatcher=dispatcher,
    )

    result = service.check_ticker("AAPL")

    assert result.checked is True
    assert result.new_filing is False
    assert dispatcher.requests == []
    assert dispatcher.initialized_groups == []


def test_daily_sync_updates_sync_history(delta_harness) -> None:
    session_factory, dispatcher = delta_harness
    service = DeltaSyncService(
        session_factory=session_factory,
        sec_client_factory=lambda: FakeDeltaSecClient(
            DeltaFilingMetadata(
                accession_number="0000320193-24-000123",
                filing_date=date(2024, 11, 1),
            )
        ),
        dispatcher=dispatcher,
    )

    result = service.run_daily_sync()

    assert result.tickers_checked == 1
    assert result.new_filings == 1
    assert result.errors == 0
    assert result.duration_secs >= 0
    with session_scope(session_factory) as session:
        histories = list(session.scalars(select(SyncHistory)))
        assert len(histories) == 1
        assert histories[0].tickers_checked == 1
        assert histories[0].new_filings == 1
        assert histories[0].errors == 0
