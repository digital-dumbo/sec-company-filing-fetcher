import asyncio

import httpx

from app.core.logging import configure_logging
from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker
from app.sec.client import SECClient
from app.services.ingestion import Fetch10KPipeline
from app.services.progress import RedisProgressStore
from app.tasks.celery_app import celery_app


@celery_app.task(
    bind=True,
    name="app.tasks.fetch.fetch_10k_task",
    max_retries=4,
    default_retry_delay=2,
    autoretry_for=(httpx.HTTPStatusError, httpx.TimeoutException),
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
)
def fetch_10k_task(self, *, ticker: str, cik: str, task_group_id: str) -> dict[str, object]:
    configure_logging(service="worker")
    engine = get_engine()
    init_db(engine)
    pipeline = Fetch10KPipeline(
        session_factory=get_sessionmaker(engine),
        sec_client_factory=SECClient,
        progress_store=RedisProgressStore(),
    )
    result = asyncio.run(
        pipeline.run(
            ticker=ticker,
            cik=cik,
            task_group_id=task_group_id,
            task_id=self.request.id,
        )
    )
    return {
        "ticker": result.ticker,
        "task_group_id": result.task_group_id,
        "status": result.status,
        "accession_number": result.accession_number,
        "pdf_path": result.pdf_path,
        "error": result.error,
        "cache_hit": result.cache_hit,
    }
