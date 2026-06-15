# Local Sandbox Setup and End-to-End Testing

This guide shows how to run the SEC Company Filing Fetcher locally, reset local state, verify the API flow, inspect SQLite, inspect Redis progress, and review logs.

## Prerequisites

- macOS with Homebrew, or equivalent native libraries for WeasyPrint.
- `uv` installed.
- Redis available locally.
- A real organization/contact value for SEC User-Agent compliance.

From the repository root:

```bash
cd /Users/manishhmundra/dev/company/sec-company-filing-fetcher
```

## 1. Install Python Dependencies

```bash
uv sync
```

## 2. Configure Local Environment

```bash
cp .env.example .env
```

Edit `.env` and set:

```text
ORG_NAME=Your real organization or name
CONTACT_EMAIL=your-real-email@example.com
```

Useful defaults:

```text
DATABASE_URL=sqlite:///./data/sec_pipeline.db
REDIS_URL=redis://localhost:6379/0
API_BASE_URL=http://127.0.0.1:8000
UI_HOST=127.0.0.1
UI_PORT=7862
SEC_RATE_LIMIT=10/s
```

## 3. Install and Verify Native PDF Dependencies

```bash
brew bundle install
scripts/check_native_deps.sh
```

The check should print:

```text
WeasyPrint native dependency check passed: ...
```

## 4. Start or Verify Redis

Option A, foreground process:

```bash
redis-server --port 6379
```

Option B, Homebrew service:

```bash
brew services start redis
redis-cli ping
```

Expected:

```text
PONG
```

## 5. Reset or Truncate the Local Sandbox

Use this when you want a clean local run.

Full reset:

```bash
scripts/stop_app.sh
rm -f data/sec_pipeline.db
rm -rf data/active data/archive
rm -f logs/application-log.json
```

Table-only truncate while keeping the DB file:

```bash
sqlite3 data/sec_pipeline.db "DELETE FROM filing_search; DELETE FROM filing_records; DELETE FROM task_groups; DELETE FROM sync_history; DELETE FROM company_metadata; VACUUM;"
```

If `sqlite3` is not installed, use Python through `uv`:

```bash
uv run python -c "from app.db.session import get_engine; from sqlalchemy import text; e=get_engine(); c=e.connect(); c.execute(text('DELETE FROM filing_records')); c.execute(text('DELETE FROM task_groups')); c.execute(text('DELETE FROM sync_history')); c.execute(text('DELETE FROM company_metadata')); c.commit(); c.close()"
```

After deleting the DB file, the application recreates schema automatically when bootstrap/API/worker calls `init_db()`.

## 6. Bootstrap the SEC Company Directory

```bash
scripts/bootstrap_only.sh
```

Expected:

```text
Loaded {count} tickers into SQLite.
```

Verify ticker count:

```bash
sqlite3 data/sec_pipeline.db "SELECT COUNT(*) AS tickers FROM company_metadata;"
sqlite3 data/sec_pipeline.db "SELECT ticker, cik, company_name FROM company_metadata WHERE ticker IN ('AAPL','META','GOOGL','ORCL') ORDER BY ticker;"
```

If this count is `0` or expected tickers are missing, rerun bootstrap and confirm SEC access is working.

## 7. Run Quality Checks

```bash
uv run ruff check .
uv run pytest
scripts/check_native_deps.sh
```

To run everything the project script covers:

```bash
scripts/check.sh
```

## 8. Start Application Services

Open separate terminal tabs from the repo root.

Terminal 1, API:

```bash
scripts/start_api.sh
```

Terminal 2, Celery worker:

```bash
scripts/start_worker.sh
```

Terminal 3, Celery beat:

```bash
scripts/start_beat.sh
```

Terminal 4, UI:

```bash
scripts/start_ui.sh
```

Open:

```text
http://127.0.0.1:7862
```

If an older UI is still listening on `7861`, stop it with `scripts/stop_app.sh` or update `UI_PORT` in `.env`.

## 9. Verify Health

```bash
curl -s http://127.0.0.1:8000/health
```

Expected shape:

```json
{
  "status": "ok",
  "sqlite": "connected",
  "redis": "connected",
  "celery": {
    "workers": "connected",
    "worker_count": 1
  },
  "company_count": 10080,
  "ticker_count": 10080,
  "bootstrap_complete": true
}
```

Troubleshooting:

- `bootstrap_complete=false`: run `scripts/bootstrap_only.sh`.
- `redis=unavailable`: start Redis and retry.
- `celery.workers=unavailable`: start `scripts/start_worker.sh`.

## 10. Run an End-to-End API Fetch

Submit one or more tickers:

```bash
curl -s -X POST http://127.0.0.1:8000/api/fetch \
  -H "Content-Type: application/json" \
  -d '{"tickers":["AAPL","MSFT"]}'
```

Save the returned `task_group_id`, then poll:

```bash
curl -s http://127.0.0.1:8000/api/status/YOUR_TASK_GROUP_ID
```

Repeat until status is `COMPLETED`, `PARTIAL_FAILURE`, or `FAILED`.

Download a latest PDF:

```bash
curl -L -o /tmp/AAPL-latest-10k.pdf http://127.0.0.1:8000/api/files/AAPL/latest
ls -lh /tmp/AAPL-latest-10k.pdf
```

Check history:

```bash
curl -s http://127.0.0.1:8000/api/files/AAPL/history
```

Check invalid ticker handling:

```bash
curl -s -X POST http://127.0.0.1:8000/api/fetch \
  -H "Content-Type: application/json" \
  -d '{"tickers":["NOTAREALTICKER"]}'
```

Expected HTTP status is `422`.

## 11. Verify SQLite State

Task groups:

```bash
sqlite3 data/sec_pipeline.db "SELECT task_group_id, tickers, total, completed, failed, status, created_at, completed_at FROM task_groups ORDER BY id DESC LIMIT 5;"
```

Filing records:

```bash
sqlite3 data/sec_pipeline.db "SELECT ticker, accession_number, filing_date, status, active_pdf_path, archived_pdf_path, last_error FROM filing_records ORDER BY id DESC LIMIT 10;"
```

Join one task group to filings:

```bash
sqlite3 data/sec_pipeline.db "SELECT tg.task_group_id, fr.ticker, fr.status, fr.filing_date, fr.active_pdf_path, fr.last_error FROM task_groups tg LEFT JOIN filing_records fr ON fr.task_group_id = tg.task_group_id WHERE tg.task_group_id = 'YOUR_TASK_GROUP_ID';"
```

Daily sync history:

```bash
sqlite3 data/sec_pipeline.db "SELECT run_at, tickers_checked, new_filings, errors, duration_secs FROM sync_history ORDER BY id DESC LIMIT 5;"
```

Full-text search table smoke check:

```bash
sqlite3 data/sec_pipeline.db "SELECT ticker, company_name, accession_number FROM filing_search LIMIT 5;"
```

## 12. Verify Filesystem Output

```bash
find data/active -type f -name '*.pdf' -maxdepth 6
find data/archive -type f -name '*.pdf' -maxdepth 6
```

Expected active path pattern:

```text
data/active/AAPL/10-K/2024/AAPL_10-K_2024-11-01.pdf
```

Archive path pattern:

```text
data/archive/AAPL/10-K/2023/AAPL_10-K_2023-11-02_archived_20260615T100000Z.pdf
```

## 13. Verify Redis Progress

List active task group progress keys:

```bash
redis-cli keys 'task_group:*'
```

Inspect a specific task group:

```bash
redis-cli hgetall task_group:YOUR_TASK_GROUP_ID
```

Expected fields:

```text
total
2
completed
1
failed
0
status
PROCESSING
```

Redis progress keys expire after 24 hours. SQLite is the durable source of truth.

## 14. Verify Logs

Tail raw JSON logs:

```bash
tail -n 30 logs/application-log.json
```

Pretty-print recent logs:

```bash
tail -n 20 logs/application-log.json | while read -r line; do echo "$line" | python -m json.tool; done
```

Find failures:

```bash
grep '"level":"error"' logs/application-log.json
grep 'task_failed' logs/application-log.json
grep 'unknown_tickers_rejected' logs/application-log.json
```

Successful worker flow normally includes:

```text
task_start
submissions_fetch
cache_miss
html_download
pdf_convert
task_complete
```

Cached flow includes:

```text
task_start
submissions_fetch
cache_hit
```

## 15. Stop Local Services

```bash
scripts/stop_app.sh
```

This stops known API, UI, Celery worker, Celery beat, and Redis listener processes on the configured local ports.

## Sandbox Troubleshooting Checklist

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| `META` or `GOOGL` rejected as unknown | Company directory not bootstrapped or stale. | Run `scripts/bootstrap_only.sh` and verify `company_metadata`. |
| `/health` says Redis unavailable | Redis not running or wrong `REDIS_URL`. | Start Redis and check `redis-cli ping`. |
| `/health` says Celery unavailable | Worker not running or cannot connect to Redis. | Start `scripts/start_worker.sh`. |
| Status stays `PROCESSING` | Worker is not consuming queue or task failed before updating DB. | Check worker terminal, Redis, and logs. |
| PDF conversion fails with native library error | Missing WeasyPrint native dependencies. | Run `brew bundle install` and `scripts/check_native_deps.sh`. |
| No active filing found on latest endpoint | Task has not completed, failed, or file path is missing. | Check `/api/status`, `filing_records`, and `data/active`. |
| SEC returns errors | Missing/invalid User-Agent, rate limiting, or network issue. | Confirm `ORG_NAME`, `CONTACT_EMAIL`, and `SEC_RATE_LIMIT=10/s`. |

