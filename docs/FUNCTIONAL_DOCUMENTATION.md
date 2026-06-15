# SEC Company Filing Fetcher Functional Documentation

This document explains what the SEC Company Filing Fetcher does from a user and business-flow perspective. It also maps user-facing actions to the internal models and payloads that move through each layer.

## Product Summary

The application fetches the latest SEC EDGAR 10-K filing for one or more public-company tickers, converts the filing HTML into a PDF, stores the latest PDF locally, archives older active PDFs for the same ticker, and exposes status/history through both an API and local Gradio UI.

The flow depends on a local SEC ticker directory loaded from `https://www.sec.gov/files/company_tickers.json`. If that directory is empty or stale, valid tickers such as `META`, `GOOGL`, or `ORCL` may be rejected until bootstrap is rerun.

## Functional Actors

| Actor | Goal |
| --- | --- |
| Business user | Submit tickers and download latest 10-K PDFs. |
| Operations user | Check service health, task progress, logs, and DB state. |
| Developer/tester | Validate API responses, worker behavior, and persistence. |
| Scheduler | Check active tickers daily for newer 10-K filings. |

## Functional Flow

```mermaid
flowchart TD
    Start["User enters tickers"] --> Normalize["Normalize: trim, uppercase, deduplicate"]
    Normalize --> Validate["Validate against company_metadata"]
    Validate -->|Unknown ticker| Reject["Return 422 with unknown tickers"]
    Validate -->|Known tickers| TaskGroup["Create task group"]
    TaskGroup --> Queue["Queue one worker task per ticker"]
    Queue --> Poll["User polls status"]
    Queue --> Worker["Worker processes each ticker"]
    Worker --> Latest["Find latest 10-K metadata"]
    Latest -->|No 10-K| Fail["Mark ticker/task failed"]
    Latest -->|Already cached| Cache["Return active cached PDF"]
    Latest -->|Needs fetch| Download["Download filing HTML"]
    Download --> Convert["Convert HTML to PDF"]
    Convert --> Archive["Archive old active PDF for ticker"]
    Archive --> Active["Mark new PDF ACTIVE"]
    Cache --> Complete["Increment completed"]
    Active --> Complete
    Fail --> Done["Task group becomes COMPLETED, PARTIAL_FAILURE, or FAILED"]
    Complete --> Done
    Poll --> Done
    Done --> DownloadPdf["User downloads latest PDF or reviews history"]
```

## User-Facing Features

### Health Check

`GET /health` confirms local dependencies and bootstrap state.

Sample:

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

### Submit Fetch Request

`POST /api/fetch`

Input:

```json
{
  "tickers": ["aapl", "MSFT", "AAPL"]
}
```

Behavior:

- Tickers are stripped, uppercased, and deduplicated.
- Empty values are removed.
- Every ticker must exist in `company_metadata`.
- One task group is created for the accepted batch.
- One Celery task is queued per ticker.

Response:

```json
{
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e",
  "message": "Processing 2 tickers. Poll /api/status/{task_group_id} for updates."
}
```

Unknown ticker response:

```json
{
  "detail": "Unknown tickers: ['ZZZZ']. Ensure tickers exist in SEC directory."
}
```

### Check Batch Status

`GET /api/status/{task_group_id}`

Sample while processing:

```json
{
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e",
  "status": "PROCESSING",
  "total": 2,
  "completed": 1,
  "failed": 0,
  "results": [
    {
      "ticker": "AAPL",
      "status": "ACTIVE",
      "filing_date": "2024-11-01",
      "fiscal_year": "2024",
      "pdf_download_url": "/api/files/AAPL/latest",
      "error": null
    },
    {
      "ticker": "MSFT",
      "status": "PENDING",
      "filing_date": null,
      "fiscal_year": null,
      "pdf_download_url": null,
      "error": "Waiting for worker result."
    }
  ]
}
```

Sample failed ticker without a filing row:

```json
{
  "ticker": "AAPL",
  "status": "FAILED",
  "filing_date": null,
  "fiscal_year": null,
  "pdf_download_url": null,
  "error": "No filing record available for this ticker."
}
```

### Download Latest PDF

`GET /api/files/{ticker}/latest`

Behavior:

- Returns the active PDF file for the ticker.
- Uses `application/pdf`.
- Returns `404` if no active filing exists or the recorded file path is missing.

### View Filing History

`GET /api/files/{ticker}/history`

Sample:

```json
{
  "ticker": "AAPL",
  "filings": [
    {
      "accession_number": "0000320193-24-000123",
      "filing_date": "2024-11-01",
      "status": "ACTIVE",
      "pdf_url": "/api/files/AAPL/latest"
    },
    {
      "accession_number": "0000320193-23-000077",
      "filing_date": "2023-11-02",
      "status": "ARCHIVED",
      "pdf_url": "/api/files/AAPL/archive/0000320193-23-000077"
    }
  ]
}
```

Archived file serving is currently a placeholder and returns `501`.

## Model Flow by Layer

### UI Layer

The Gradio UI accepts comma-separated or newline-separated tickers.

Input:

```text
AAPL, MSFT
GOOGL
```

Normalized request sent to API:

```json
{
  "tickers": ["AAPL", "MSFT", "GOOGL"]
}
```

Displayed result table:

| Request ID | Ticker | Status | Filing Date | Download URL | Error |
| --- | --- | --- | --- | --- | --- |
| `6f47...` | `AAPL` | `ACTIVE` | `2024-11-01` | `/api/files/AAPL/latest` |  |
| `6f47...` | `MSFT` | `PENDING` |  |  | `Waiting for worker result.` |

### API Layer

`FetchRequest`:

```json
{
  "tickers": ["AAPL", "MSFT"]
}
```

`FetchResponse`:

```json
{
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e",
  "message": "Processing 2 tickers. Poll /api/status/{task_group_id} for updates."
}
```

`StatusResponse` combines task group counters and filing rows. If a task group exists but no filing row exists yet for a ticker, the API synthesizes a pending or failed row so the UI can show every requested ticker.

### Service Layer

`FilingApiService.submit_fetch()`:

1. Reads `company_metadata` by ticker.
2. Rejects the full request if any ticker is unknown.
3. Creates `task_groups` with `PROCESSING`.
4. Initializes Redis progress hash `task_group:{task_group_id}`.
5. Dispatches Celery tasks to queue `throttled_api`.

Dispatch payload:

```json
{
  "ticker": "AAPL",
  "cik": "0000320193",
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e"
}
```

### Worker Layer

`Fetch10KPipeline.run()` processes one ticker:

1. Fetch latest filing metadata from SEC submissions.
2. If the same accession number is already active and the PDF file exists, mark the task complete as a cache hit.
3. Otherwise upsert a `filing_records` row as `DOWNLOADING`.
4. Download the primary document HTML.
5. Convert HTML to PDF with WeasyPrint.
6. Move older active PDFs for the ticker into `data/archive`.
7. Mark the new row `ACTIVE`.
8. Update task group counters and Redis progress.

Worker result:

```json
{
  "ticker": "AAPL",
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e",
  "status": "ACTIVE",
  "accession_number": "0000320193-24-000123",
  "pdf_path": "data/active/AAPL/10-K/2024/AAPL_10-K_2024-11-01.pdf",
  "error": null,
  "cache_hit": false
}
```

### Database Layer

Company metadata row:

```json
{
  "cik": "0000320193",
  "ticker": "AAPL",
  "company_name": "Apple Inc."
}
```

Task group row:

```json
{
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e",
  "tickers": "[\"AAPL\", \"MSFT\"]",
  "total": 2,
  "completed": 1,
  "failed": 0,
  "status": "PROCESSING"
}
```

Active filing row:

```json
{
  "ticker": "AAPL",
  "cik": "0000320193",
  "form_type": "10-K",
  "filing_date": "2024-11-01",
  "accession_number": "0000320193-24-000123",
  "primary_document": "aapl-20240928.htm",
  "source_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm",
  "status": "ACTIVE",
  "active_pdf_path": "data/active/AAPL/10-K/2024/AAPL_10-K_2024-11-01.pdf",
  "archived_pdf_path": null,
  "file_size_bytes": 123456,
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e"
}
```

### Redis Progress Layer

Redis hash key:

```text
task_group:6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e
```

Hash fields:

```json
{
  "total": "2",
  "completed": "1",
  "failed": "0",
  "status": "PROCESSING"
}
```

The hash expires after 24 hours. SQLite remains the source of truth for persisted status.

### SEC Source Layer

Company directory source:

```text
https://www.sec.gov/files/company_tickers.json
```

Submission source:

```text
https://data.sec.gov/submissions/CIK0000320193.json
```

Archive document source:

```text
https://www.sec.gov/Archives/edgar/data/320193/{accession_without_dashes}/{primary_document}
```

### Logging Layer

Log rows are JSON lines. Example:

```json
{
  "ticker": "AAPL",
  "task_id": "celery-task-id",
  "task_group_id": "6f47d404-2f5d-4ce5-9db3-4c739c2bbd2e",
  "service": "worker",
  "step": "pdf_convert",
  "duration_ms": 842,
  "extra": {
    "pdf_path": "data/active/AAPL/10-K/2024/AAPL_10-K_2024-11-01.pdf"
  },
  "event": "pdf_convert",
  "level": "info",
  "timestamp": "2026-06-15T10:00:00.000000Z"
}
```

## Error and Edge Cases

| Scenario | User/API Result | Where to Verify |
| --- | --- | --- |
| Unknown ticker | `422 Unknown tickers` | API response and `unknown_tickers_rejected` log. |
| Company directory not bootstrapped | Health has `bootstrap_complete=false`; most fetches fail as unknown. | `/health`, `company_metadata` count. |
| Redis unavailable | Health `redis=unavailable`; dispatch/progress may fail. | `/health`, Redis process. |
| Celery worker unavailable | Health `celery.workers=unavailable`; queued work will not complete. | `/health`, worker terminal. |
| No 10-K found | Ticker status `FAILED`. | `/api/status`, worker log. |
| SEC/network/native PDF error | Ticker status `FAILED` after retries or task failure. | Worker terminal and JSON logs. |
| Existing PDF cache hit | Status becomes `ACTIVE` without downloading HTML again. | Worker log `cache_hit`. |
| Newer filing for same ticker | Old active file moves to archive; new filing becomes active. | `filing_records`, `data/archive`, `data/active`. |

