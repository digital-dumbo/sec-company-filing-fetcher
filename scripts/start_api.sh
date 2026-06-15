#!/usr/bin/env bash
set -euo pipefail

uv run uvicorn app.api.main:app --host 127.0.0.1 --port 8000 --reload
