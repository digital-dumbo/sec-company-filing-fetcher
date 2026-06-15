from pathlib import Path
from typing import Any

import structlog

from app.core.config import settings


def add_default_service(service: str | None) -> structlog.types.Processor:
    def processor(
        logger: Any,
        method_name: str,
        event_dict: structlog.types.EventDict,
    ) -> structlog.types.EventDict:
        if service is not None:
            event_dict.setdefault("service", service)
        return event_dict

    return processor


def configure_logging(service: str | None = None, log_dir: Path | None = None) -> Path:
    resolved_log_dir = Path(log_dir if log_dir is not None else settings.log_dir)
    resolved_log_dir.mkdir(parents=True, exist_ok=True)
    log_file = resolved_log_dir / "application-log.json"
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            add_default_service(service),
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(file=open(log_file, "a", buffering=1)),  # noqa: SIM115
    )
    return log_file
