import argparse
import asyncio

from sqlalchemy.orm import sessionmaker

from app.db.repositories import count_tickers, upsert_company
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker, session_scope
from app.sec.client import SECClient
from app.sec.parsers import CompanyDirectoryEntry


async def fetch_company_directory() -> list[CompanyDirectoryEntry]:
    async with SECClient() as client:
        return await client.fetch_company_directory()


async def bootstrap_company_directory(
    session_factory: sessionmaker | None = None,
) -> int:
    entries = await fetch_company_directory()
    return persist_company_directory(entries, session_factory=session_factory)


def persist_company_directory(
    entries: list[CompanyDirectoryEntry],
    *,
    session_factory: sessionmaker | None = None,
) -> int:
    with session_scope(session_factory) as session:
        for entry in entries:
            upsert_company(
                session,
                cik=entry.cik,
                ticker=entry.ticker,
                company_name=entry.company_name,
            )
        return count_tickers(session)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load SEC company ticker metadata into SQLite.")
    parser.add_argument(
        "--database-url",
        default=None,
        help="Optional SQLAlchemy database URL. Defaults to app settings.",
    )
    args = parser.parse_args()

    engine = get_engine(args.database_url)
    init_db(engine)
    session_factory = get_sessionmaker(engine)
    ticker_count = asyncio.run(bootstrap_company_directory(session_factory))
    print(f"Loaded {ticker_count} tickers into SQLite.")


if __name__ == "__main__":
    main()
