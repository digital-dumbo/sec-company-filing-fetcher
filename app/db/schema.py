from sqlalchemy import Engine, text

from app.db.models import Base
from app.db.session import get_engine

FTS_SCHEMA_SQL = """
DROP TRIGGER IF EXISTS filing_records_ai;
DROP TRIGGER IF EXISTS filing_records_au;
DROP TRIGGER IF EXISTS filing_records_ad;

CREATE VIRTUAL TABLE IF NOT EXISTS filing_search USING fts5(
    ticker,
    company_name,
    form_type,
    filing_date,
    status,
    accession_number,
    content='filing_records',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS filing_records_ai AFTER INSERT ON filing_records BEGIN
    INSERT INTO filing_search(
        rowid,
        ticker,
        company_name,
        form_type,
        filing_date,
        status,
        accession_number
    )
    VALUES (
        new.id,
        new.ticker,
        (SELECT company_name FROM company_metadata WHERE cik = new.cik AND ticker = new.ticker),
        new.form_type,
        new.filing_date,
        new.status,
        new.accession_number
    );
END;

CREATE TRIGGER IF NOT EXISTS filing_records_au AFTER UPDATE ON filing_records BEGIN
    INSERT INTO filing_search(
        filing_search,
        rowid,
        ticker,
        company_name,
        form_type,
        filing_date,
        status,
        accession_number
    )
    VALUES (
        'delete',
        old.id,
        old.ticker,
        (SELECT company_name FROM company_metadata WHERE cik = old.cik AND ticker = old.ticker),
        old.form_type,
        old.filing_date,
        old.status,
        old.accession_number
    );
    INSERT INTO filing_search(
        rowid,
        ticker,
        company_name,
        form_type,
        filing_date,
        status,
        accession_number
    )
    VALUES (
        new.id,
        new.ticker,
        (SELECT company_name FROM company_metadata WHERE cik = new.cik AND ticker = new.ticker),
        new.form_type,
        new.filing_date,
        new.status,
        new.accession_number
    );
END;

CREATE TRIGGER IF NOT EXISTS filing_records_ad AFTER DELETE ON filing_records BEGIN
    INSERT INTO filing_search(
        filing_search,
        rowid,
        ticker,
        company_name,
        form_type,
        filing_date,
        status,
        accession_number
    )
    VALUES (
        'delete',
        old.id,
        old.ticker,
        (SELECT company_name FROM company_metadata WHERE cik = old.cik AND ticker = old.ticker),
        old.form_type,
        old.filing_date,
        old.status,
        old.accession_number
    );
END;
"""


def init_db(engine: Engine | None = None) -> None:
    resolved_engine = engine or get_engine()
    Base.metadata.create_all(resolved_engine)
    with resolved_engine.begin() as connection:
        _migrate_company_metadata_unique_key(connection)
        raw_connection = connection.connection.driver_connection
        raw_connection.executescript(FTS_SCHEMA_SQL)


def rebuild_filing_search(engine: Engine | None = None) -> None:
    resolved_engine = engine or get_engine()
    with resolved_engine.begin() as connection:
        connection.execute(text("INSERT INTO filing_search(filing_search) VALUES ('rebuild')"))


def _migrate_company_metadata_unique_key(connection) -> None:
    table_rows = connection.execute(
        text(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name IN ('company_metadata', 'company_metadata_old')
            """
        )
    ).scalars()
    tables = set(table_rows)
    if "company_metadata_old" in tables:
        connection.execute(text("DROP TABLE IF EXISTS company_metadata"))
        _drop_company_metadata_indexes(connection)
        connection.execute(text("ALTER TABLE company_metadata_old RENAME TO company_metadata"))

    index_rows = connection.execute(text("PRAGMA index_list(company_metadata)")).mappings().all()
    has_unique_cik = False
    for index_row in index_rows:
        if not index_row["unique"]:
            continue
        index_name = index_row["name"]
        columns = connection.exec_driver_sql(f'PRAGMA index_info("{index_name}")').mappings().all()
        if [column["name"] for column in columns] == ["cik"]:
            has_unique_cik = True
            break

    if not has_unique_cik:
        return

    connection.execute(text("ALTER TABLE company_metadata RENAME TO company_metadata_old"))
    _drop_company_metadata_indexes(connection)
    Base.metadata.tables["company_metadata"].create(connection)
    connection.execute(
        text(
            """
            INSERT INTO company_metadata (id, cik, ticker, company_name, created_at, updated_at)
            SELECT id, cik, ticker, company_name, created_at, updated_at
            FROM company_metadata_old
            """
        )
    )
    connection.execute(text("DROP TABLE company_metadata_old"))


def _drop_company_metadata_indexes(connection) -> None:
    connection.execute(text("DROP INDEX IF EXISTS idx_company_cik"))
    connection.execute(text("DROP INDEX IF EXISTS idx_company_ticker"))
