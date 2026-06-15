from datetime import date

import httpx
import pytest
import respx

from app.core.config import Settings
from app.db.repositories import count_tickers, get_company_by_ticker
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker, session_scope
from app.sec.bootstrap import persist_company_directory
from app.sec.client import SECClient
from app.sec.parsers import CompanyDirectoryEntry, find_latest_10k, normalize_company_ticker_payload
from app.sec.urls import COMPANY_TICKERS_URL, submissions_page_url, submissions_url


def test_normalize_company_ticker_payload_pads_cik_and_sorts_by_ticker() -> None:
    entries = normalize_company_ticker_payload(
        {
            "1": {"cik_str": 1326801, "ticker": "meta", "title": "Meta Platforms Inc."},
            "0": {"cik_str": 320193, "ticker": "aapl", "title": "Apple Inc."},
        }
    )

    assert [entry.ticker for entry in entries] == ["AAPL", "META"]
    assert entries[0].cik == "0000320193"
    assert entries[0].company_name == "Apple Inc."


def test_persist_company_directory_loads_tickers_into_sqlite(tmp_path) -> None:
    engine = get_engine(f"sqlite:///{tmp_path / 'bootstrap.db'}")
    init_db(engine)
    session_factory = get_sessionmaker(engine)

    ticker_count = persist_company_directory(
        [
            CompanyDirectoryEntry(
                cik="0000320193",
                ticker="AAPL",
                company_name="Apple Inc.",
            ),
            CompanyDirectoryEntry(
                cik="0001326801",
                ticker="META",
                company_name="Meta Platforms Inc.",
            ),
        ],
        session_factory=session_factory,
    )

    assert ticker_count == 2
    with session_scope(session_factory) as session:
        assert count_tickers(session) == 2
        assert get_company_by_ticker(session, "meta").company_name == "Meta Platforms Inc."


def test_find_latest_10k_from_recent_submissions() -> None:
    filing = find_latest_10k(
        {
            "cik": "320193",
            "name": "Apple Inc.",
            "filings": {
                "recent": {
                    "accessionNumber": ["0000320193-24-000111", "0000320193-24-000123"],
                    "filingDate": ["2024-08-01", "2024-11-01"],
                    "form": ["10-Q", "10-K"],
                    "primaryDocument": ["aapl-20240629.htm", "aapl-20240928.htm"],
                }
            },
        }
    )

    assert filing is not None
    assert filing.cik == "0000320193"
    assert filing.company_name == "Apple Inc."
    assert filing.accession_number == "0000320193-24-000123"
    assert filing.filing_date == date(2024, 11, 1)
    assert filing.form_type == "10-K"
    assert filing.primary_document == "aapl-20240928.htm"
    assert (
        filing.source_url == "https://www.sec.gov/Archives/edgar/data/"
        "320193/000032019324000123/aapl-20240928.htm"
    )


def test_find_latest_10k_returns_none_when_absent() -> None:
    filing = find_latest_10k(
        {
            "cik": "320193",
            "filings": {
                "recent": {
                    "accessionNumber": ["0000320193-24-000111"],
                    "filingDate": ["2024-08-01"],
                    "form": ["10-Q"],
                    "primaryDocument": ["aapl-20240629.htm"],
                }
            },
        }
    )

    assert filing is None


@pytest.mark.asyncio
@respx.mock
async def test_sec_client_sends_required_headers_and_fetches_directory() -> None:
    settings = Settings(org_name="Acme Research", contact_email="sec@example.com")
    route = respx.get(COMPANY_TICKERS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "0": {
                    "cik_str": 320193,
                    "ticker": "aapl",
                    "title": "Apple Inc.",
                }
            },
        )
    )

    async with SECClient(settings_=settings) as client:
        entries = await client.fetch_company_directory()

    assert entries[0].ticker == "AAPL"
    request = route.calls.last.request
    assert request.headers["User-Agent"] == "Acme Research sec@example.com"
    assert request.headers["Accept-Encoding"] == "gzip, deflate"


@pytest.mark.asyncio
@respx.mock
async def test_sec_client_finds_latest_10k_from_recent_without_pagination() -> None:
    respx.get(submissions_url("0000320193")).mock(
        return_value=httpx.Response(
            200,
            json={
                "cik": "320193",
                "name": "Apple Inc.",
                "filings": {
                    "recent": {
                        "accessionNumber": ["0000320193-24-000123"],
                        "filingDate": ["2024-11-01"],
                        "form": ["10-K"],
                        "primaryDocument": ["aapl-20240928.htm"],
                    },
                    "files": [
                        {
                            "name": "CIK0000320193-submissions-001.json",
                            "filingCount": 40,
                        }
                    ],
                },
            },
        )
    )
    page_route = respx.get(submissions_page_url("CIK0000320193-submissions-001.json")).mock(
        return_value=httpx.Response(200, json={})
    )

    async with SECClient() as client:
        filing = await client.find_latest_10k("320193")

    assert filing is not None
    assert filing.accession_number == "0000320193-24-000123"
    assert not page_route.called


@pytest.mark.asyncio
@respx.mock
async def test_sec_client_falls_back_to_paginated_submissions() -> None:
    respx.get(submissions_url("0000320193")).mock(
        return_value=httpx.Response(
            200,
            json={
                "cik": "320193",
                "name": "Apple Inc.",
                "filings": {
                    "recent": {
                        "accessionNumber": ["0000320193-24-000111"],
                        "filingDate": ["2024-08-01"],
                        "form": ["10-Q"],
                        "primaryDocument": ["aapl-20240629.htm"],
                    },
                    "files": [
                        {
                            "name": "CIK0000320193-submissions-001.json",
                            "filingCount": 40,
                        }
                    ],
                },
            },
        )
    )
    page_route = respx.get(submissions_page_url("CIK0000320193-submissions-001.json")).mock(
        return_value=httpx.Response(
            200,
            json={
                "accessionNumber": ["0000320193-23-000077"],
                "filingDate": ["2023-11-02"],
                "form": ["10-K"],
                "primaryDocument": ["aapl-20230930.htm"],
            },
        )
    )

    async with SECClient() as client:
        filing = await client.find_latest_10k("0000320193")

    assert page_route.called
    assert filing is not None
    assert filing.accession_number == "0000320193-23-000077"
    assert filing.filing_date == date(2023, 11, 2)


@pytest.mark.asyncio
@respx.mock
async def test_sec_client_downloads_html_bytes() -> None:
    url = "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl.htm"
    respx.get(url).mock(
        return_value=httpx.Response(
            200,
            content=b"<html><body>10-K</body></html>",
            headers={"Content-Type": "text/html"},
        )
    )

    async with SECClient() as client:
        body = await client.download_html(url)

    assert body == b"<html><body>10-K</body></html>"
