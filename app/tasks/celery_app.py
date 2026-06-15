from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "sec_pipeline",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.tasks.fetch", "app.tasks.delta"],
)

celery_app.conf.update(
    task_routes={"app.tasks.*": {"queue": "throttled_api"}},
    task_annotations={"app.tasks.*": {"rate_limit": settings.sec_rate_limit}},
    worker_prefetch_multiplier=1,
    beat_schedule={
        "daily-delta-sync": {
            "task": "app.tasks.delta.run_daily_sync",
            "schedule": crontab(
                hour=settings.daily_sync_hour_utc,
                minute=settings.daily_sync_minute_utc,
            ),
        }
    },
    timezone="UTC",
)
