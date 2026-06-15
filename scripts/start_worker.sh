#!/usr/bin/env bash
set -euo pipefail

uv run celery -A app.tasks.celery_app:celery_app worker \
  --queues=throttled_api \
  --concurrency=10 \
  --prefetch-multiplier=1 \
  --loglevel=info
