from dataclasses import dataclass

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings


@dataclass(frozen=True)
class TaskGroupProgress:
    total: int
    completed: int
    failed: int
    status: str


class ProgressStore:
    def initialize(self, *, task_group_id: str, total: int) -> None:
        return None

    def increment_completed(self, *, task_group_id: str) -> None:
        return None

    def increment_failed(self, *, task_group_id: str) -> None:
        return None


class RedisProgressStore(ProgressStore):
    def __init__(self, redis_client: Redis | None = None) -> None:
        self.redis = redis_client or Redis.from_url(settings.redis_url, decode_responses=True)

    def health_status(self) -> str:
        try:
            return "connected" if self.redis.ping() else "unavailable"
        except RedisError:
            return "unavailable"

    def initialize(self, *, task_group_id: str, total: int) -> None:
        self.redis.hset(
            f"task_group:{task_group_id}",
            mapping={
                "total": total,
                "completed": 0,
                "failed": 0,
                "status": "PROCESSING",
            },
        )
        self.redis.expire(f"task_group:{task_group_id}", 86400)

    def increment_completed(self, *, task_group_id: str) -> None:
        self._increment(task_group_id=task_group_id, field="completed")

    def increment_failed(self, *, task_group_id: str) -> None:
        self._increment(task_group_id=task_group_id, field="failed")

    def _increment(self, *, task_group_id: str, field: str) -> None:
        key = f"task_group:{task_group_id}"
        self.redis.hincrby(key, field, 1)
        values = self.redis.hgetall(key)
        total = int(values.get("total", 0))
        completed = int(values.get("completed", 0))
        failed = int(values.get("failed", 0))
        if completed + failed < total:
            status = "PROCESSING"
        elif failed == 0:
            status = "COMPLETED"
        elif completed > 0:
            status = "PARTIAL_FAILURE"
        else:
            status = "FAILED"
        self.redis.hset(key, "status", status)
