from app.core.logging import configure_logging
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker
from app.sec.client import SECClient
from app.services.delta import DeltaSyncService
from app.services.filing_api import TaskDispatcher
from app.tasks.celery_app import celery_app


@celery_app.task(name="app.tasks.delta.run_daily_sync")
def run_daily_sync() -> dict[str, object]:
    configure_logging(service="beat")
    engine = get_engine()
    init_db(engine)
    result = DeltaSyncService(
        session_factory=get_sessionmaker(engine),
        sec_client_factory=SECClient,
        dispatcher=TaskDispatcher(),
    ).run_daily_sync()
    return {
        "tickers_checked": result.tickers_checked,
        "new_filings": result.new_filings,
        "errors": result.errors,
        "duration_secs": result.duration_secs,
    }


@celery_app.task(name="app.tasks.delta.delta_check_task")
def delta_check_task(*, ticker: str) -> dict[str, object]:
    configure_logging(service="worker")
    engine = get_engine()
    init_db(engine)
    result = DeltaSyncService(
        session_factory=get_sessionmaker(engine),
        sec_client_factory=SECClient,
        dispatcher=TaskDispatcher(),
    ).check_ticker(ticker)
    return {
        "ticker": result.ticker,
        "checked": result.checked,
        "new_filing": result.new_filing,
        "accession_number": result.accession_number,
        "error": result.error,
    }
