#!/usr/bin/env bash
set -euo pipefail

APP_NAME="SEC EDGAR Filing Fetcher"
PORTS=(8000 7861 7862 6379)

log() {
  printf '==> %s\n' "$*"
}

warn() {
  printf 'WARN: %s\n' "$*" >&2
}

kill_pid() {
  local pid="$1"
  local label="$2"

  if ! kill -0 "$pid" 2>/dev/null; then
    return 0
  fi

  log "Stopping ${label} PID ${pid}"
  kill -TERM "$pid" 2>/dev/null || true

  for _ in {1..20}; do
    if ! kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
    sleep 0.25
  done

  warn "${label} PID ${pid} did not stop after TERM; sending KILL"
  kill -KILL "$pid" 2>/dev/null || true
}

stop_port() {
  local port="$1"
  local pids

  pids="$(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -z "$pids" ]]; then
    log "No listener on port ${port}"
    return 0
  fi

  while IFS= read -r pid; do
    [[ -n "$pid" ]] || continue
    kill_pid "$pid" "listener on port ${port}"
  done <<< "$pids"
}

stop_celery_control() {
  if [[ -x ".venv/bin/celery" ]]; then
    log "Requesting Celery worker shutdown"
    .venv/bin/celery -A app.tasks.celery_app:celery_app control shutdown >/dev/null 2>&1 || true
  else
    log "Skipping Celery remote shutdown; .venv/bin/celery not found"
  fi
}

stop_matching_commands() {
  local patterns=(
    "celery -A app.tasks.celery_app:celery_app worker"
    "celery -A app.tasks.celery_app:celery_app beat"
    "uvicorn app.api.main:app"
    "python -m app.ui.gradio_app"
  )

  for pattern in "${patterns[@]}"; do
    log "Stopping processes matching: ${pattern}"
    pkill -TERM -f "$pattern" 2>/dev/null || true
  done
}

main() {
  log "Stopping ${APP_NAME} services"
  stop_celery_control
  stop_matching_commands

  for port in "${PORTS[@]}"; do
    stop_port "$port"
  done

  log "Shutdown complete"
}

main "$@"
