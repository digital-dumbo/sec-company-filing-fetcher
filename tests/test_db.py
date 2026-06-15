from datetime import date

import pytest
from sqlalchemy import inspect, select, text

from app.db.models import FilingRecord, FilingStatus, TaskGroupStatus
from app.db.repositories import (
    add_filing_record,
    create_task_group,
    get_active_filing_for_ticker,
    get_company_by_ticker,
    search_filings,
    upsert_company,
)
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker, session_scope


@pytest.fixture
def engine(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'sec_pipeline_test.db'}")
    init_db(engine)
    return engine


@pytest.fixture
def session_factory(engine):
    return get_sessionmaker(engine)


def test_init_db_creates_prd_tables_and_fts(engine) -> None:
    inspector = inspect(engine)

    assert {
        "company_metadata",
        "filing_records",
        "task_groups",
        "sync_history",
        "filing_search",
    }.issubset(set(inspector.get_table_names()))

    indexes = {index["name"] for index in inspector.get_indexes("filing_records")}
    assert {
        "idx_filing_ticker",
        "idx_filing_status",
        "idx_filing_group",
        "idx_filing_date",
    }.issubset(indexes)

    with engine.connect() as connection:
        triggers = connection.execute(
            text(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'trigger'
                ORDER BY name
                """
            )
        ).scalars()
        assert set(triggers) == {
            "filing_records_ad",
            "filing_records_ai",
            "filing_records_au",
        }


def test_company_upsert_and_task_group_helpers(session_factory) -> None:
    with session_scope(session_factory) as session:
        company = upsert_company(
            session,
            cik="0000320193",
            ticker="aapl",
            company_name="Apple Inc.",
        )
        task_group = create_task_group(
            session,
            task_group_id="task-group-1",
            tickers=["aapl", "meta"],
        )

        assert company.ticker == "AAPL"
        assert task_group.tickers == '["AAPL", "META"]'
        assert task_group.total == 2
        assert task_group.status == TaskGroupStatus.pending.value

    with session_scope(session_factory) as session:
        company = upsert_company(
            session,
            cik="0000320193",
            ticker="AAPL",
            company_name="Apple Incorporated",
        )

        assert company.id == 1
        assert get_company_by_ticker(session, "aapl").company_name == "Apple Incorporated"


def test_company_metadata_allows_multiple_tickers_for_same_cik(session_factory) -> None:
    with session_scope(session_factory) as session:
        upsert_company(
            session,
            cik="0001652044",
            ticker="GOOG",
            company_name="Alphabet Inc.",
        )
        upsert_company(
            session,
            cik="0001652044",
            ticker="GOOGL",
            company_name="Alphabet Inc.",
        )

        assert get_company_by_ticker(session, "GOOG").cik == "0001652044"
        assert get_company_by_ticker(session, "GOOGL").cik == "0001652044"


def test_filing_search_fts_tracks_insert_update_and_delete(session_factory) -> None:
    with session_scope(session_factory) as session:
        upsert_company(
            session,
            cik="0000320193",
            ticker="AAPL",
            company_name="Apple Inc.",
        )
        filing = add_filing_record(
            session,
            ticker="aapl",
            cik="0000320193",
            filing_date=date(2024, 11, 1),
            accession_number="0000320193-24-000123",
            primary_document="aapl-20240928.htm",
            source_url="https://www.sec.gov/example",
            status=FilingStatus.active,
            active_pdf_path="/tmp/AAPL_10-K_2024-11-01.pdf",
        )
        filing_id = filing.id

    with session_scope(session_factory) as session:
        results = search_filings(session, "apple")
        assert [result.accession_number for result in results] == ["0000320193-24-000123"]
        assert get_active_filing_for_ticker(session, "aapl").id == filing_id

        filing = session.get(FilingRecord, filing_id)
        filing.status = FilingStatus.archived.value

    with session_scope(session_factory) as session:
        results = search_filings(session, "ARCHIVED")
        assert [result.id for result in results] == [filing_id]
        assert get_active_filing_for_ticker(session, "AAPL") is None

        filing = session.get(FilingRecord, filing_id)
        session.delete(filing)

    with session_scope(session_factory) as session:
        assert search_filings(session, "apple") == []


def test_session_scope_rolls_back_on_error(session_factory) -> None:
    with pytest.raises(RuntimeError, match="boom"), session_scope(session_factory) as session:
        upsert_company(
            session,
            cik="0000320193",
            ticker="AAPL",
            company_name="Apple Inc.",
        )
        raise RuntimeError("boom")

    with session_scope(session_factory) as session:
        rows = session.execute(select(FilingRecord)).scalars().all()
        assert rows == []
        assert get_company_by_ticker(session, "AAPL") is None
