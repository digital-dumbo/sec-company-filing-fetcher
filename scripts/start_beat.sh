#!/usr/bin/env bash
set -euo pipefail

uv run celery -A app.tasks.celery_app:celery_app beat --loglevel=info
