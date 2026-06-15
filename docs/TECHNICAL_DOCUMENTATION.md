# SEC Company Filing Fetcher Technical Documentation

This document describes the current FastAPI, Celery, Redis, SQLite, and Gradio implementation for the SEC EDGAR 10-K filing fetcher. It is intended for developers, testers, product owners, scrum masters, architects, and security reviewers who need a shared understanding of the runtime shape and verification points.

## Audience View

| Role | What to Use This For |
| --- | --- |
| Developer | Understand modules, data flow, state transitions, local commands, and extension points. |
| Tester | Build API, worker, DB, file, and log test coverage around concrete behavior. |
| Product Owner | Validate the MVP behavior against the PRD and user-facing workflow. |
| Scrum Master | Track implementation scope by component and operational milestone. |
| Architect | Review service boundaries, async execution, persistence, and operational risks. |
| Security Reviewer | Review SEC access policy, local secrets, data retention, logging, and network surfaces. |

## Runtime Summary

The application accepts ticker requests from a Gradio UI or REST API, validates tickers against a locally bootstrapped SEC company directory, creates a task group in SQLite, enqueues one Celery task per ticker through Redis, fetches latest 10-K filing metadata and HTML from SEC EDGAR, converts the HTML to PDF with WeasyPrint, stores PDF files under `data/`, and records status/history in SQLite.

The default local ports are:

| Service | Default |
| --- | --- |
| FastAPI | `http://127.0.0.1:8000` |
| Gradio UI | `http://127.0.0.1:7862` |
| Redis | `redis://localhost:6379/0` |
| SQLite | `data/sec_pipeline.db` |

## High-Level Component Diagram

```mermaid
flowchart LR
    UI["Gradio UI<br/>app/ui/gradio_app.py"]
    API["FastAPI<br/>app/api"]
    Service["FilingApiService<br/>app/services/filing_api.py"]
    Redis["Redis<br/>broker, backend, progress hash"]
    Worker["Celery Worker<br/>app/tasks/fetch.py"]
    Beat["Celery Beat<br/>app/tasks/delta.py"]
    Pipeline["Fetch10KPipeline<br/>app/services/ingestion.py"]
    SEC["SEC EDGAR APIs<br/>company_tickers, submissions, archive"]
    PDF["WeasyPrint PDF converter<br/>app/services/pdf.py"]
    DB["SQLite + SQLAlchemy<br/>data/sec_pipeline.db"]
    Files["PDF filesystem<br/>data/active, data/archive"]
    Logs["JSON logs<br/>logs/application-log.json"]

    UI --> API
    API --> Service
    Service --> DB
    Service --> Redis
    Service --> Worker
    Worker --> Pipeline
    Pipeline --> SEC
    Pipeline --> PDF
    PDF --> Files
    Pipeline --> DB
    Pipeline --> Redis
    Beat --> Redis
    Beat --> DB
    Beat --> SEC
    API --> Logs
    Worker --> Logs
    Beat --> Logs
```

## End-to-End Sequence

```mermaid
sequenceDiagram
    participant User
    participant UI as Gradio UI
    participant API as FastAPI
    participant Service as FilingApiService
    participant DB as SQLite
    participant Redis
    participant Worker as Celery Worker
    participant SEC as SEC EDGAR
    participant PDF as WeasyPrint
    participant FS as data/ files

    User->>UI: Submit AAPL, MSFT
    UI->>API: POST /api/fetch
    API->>Service: submit_fetch(tickers)
    Service->>DB: Validate company_metadata
    Service->>DB: Insert task_groups row
    Service->>Redis: Initialize task_group:{id}
    Service->>Worker: Enqueue fetch_10k_task per ticker
    API-->>UI: 202 task_group_id
    loop Poll
        UI->>API: GET /api/status/{task_group_id}
        API->>DB: Read task_groups and filing_records
        API-->>UI: Current status/results
    end
    Worker->>SEC: GET submissions JSON
    SEC-->>Worker: Latest 10-K metadata
    Worker->>SEC: GET filing primary document HTML
    SEC-->>Worker: HTML bytes
    Worker->>PDF: Convert HTML to PDF
    PDF->>FS: Write data/active/{ticker}/10-K/{year}/file.pdf
    Worker->>DB: Upsert filing_records ACTIVE
    Worker->>Redis: Increment completed/failed
    UI->>API: GET /api/files/{ticker}/latest
    API->>FS: Stream active PDF
```

## Module Responsibilities

| Area | Files | Responsibility |
| --- | --- | --- |
| API | `app/api/main.py`, `app/api/routes.py`, `app/api/schemas.py`, `app/api/dependencies.py` | FastAPI app creation, request/response validation, REST endpoints, dependency injection. |
| Config/logging | `app/core/config.py`, `app/core/logging.py`, `app/core/paths.py` | `.env` settings, SEC headers, JSON logging, active/archive path generation. |
| Database | `app/db/models.py`, `app/db/repositories.py`, `app/db/schema.py`, `app/db/session.py` | SQLAlchemy models, repository methods, schema initialization, FTS triggers, session lifecycle. |
| SEC client | `app/sec/client.py`, `app/sec/bootstrap.py`, `app/sec/parsers.py`, `app/sec/urls.py` | SEC URL construction, company directory bootstrap, submissions fetch, latest 10-K parsing. |
| Services | `app/services/filing_api.py`, `app/services/ingestion.py`, `app/services/pdf.py`, `app/services/progress.py`, `app/services/delta.py`, `app/services/celery_health.py` | Business orchestration, worker pipeline, PDF conversion, Redis progress, daily delta check, health. |
| Tasks | `app/tasks/celery_app.py`, `app/tasks/fetch.py`, `app/tasks/delta.py` | Celery app config, queue routing, rate limiting, fetch and delta task entrypoints. |
| UI | `app/ui/gradio_app.py` | Local browser UI for submitting ticker batches and polling task status. |
| Scripts | `scripts/*.sh` | Local bootstrap, checks, service startup, service shutdown. |

## API Surface

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Reports SQLite, Redis, Celery worker, company count, ticker count, and bootstrap state. |
| `POST` | `/api/fetch` | Accepts one or more tickers and enqueues latest 10-K fetch tasks. |
| `GET` | `/api/status/{task_group_id}` | Returns task group progress and per-ticker results. |
| `GET` | `/api/files/{ticker}/latest` | Streams the latest active PDF for a ticker. |
| `GET` | `/api/files/{ticker}/history` | Returns filing history rows for a ticker. |
| `GET` | `/api/files/{ticker}/archive/{accession_number}` | Placeholder endpoint, currently returns `501`. |

## Data Model

| Table | Purpose | Key Columns |
| --- | --- | --- |
| `company_metadata` | Local SEC ticker directory. | `cik`, `ticker`, `company_name`, timestamps. |
| `task_groups` | One API submission or delta-triggered batch. | `task_group_id`, `tickers`, `total`, `completed`, `failed`, `status`. |
| `filing_records` | One discovered filing and generated PDF state. | `ticker`, `cik`, `form_type`, `filing_date`, `accession_number`, `status`, file paths, task ids. |
| `sync_history` | Daily delta run summary. | `run_at`, `tickers_checked`, `new_filings`, `errors`, `duration_secs`. |
| `filing_search` | SQLite FTS5 virtual table backed by triggers. | Search projection for filings. |

### Status Values

`filing_records.status`:

```text
PENDING -> DOWNLOADING -> CONVERTING -> ACTIVE
                                      -> FAILED
ACTIVE -> ARCHIVED
```

`task_groups.status`:

```text
PENDING -> PROCESSING -> COMPLETED
                      -> PARTIAL_FAILURE
                      -> FAILED
```

## Detailed Sequences

### Company Directory Bootstrap

```mermaid
sequenceDiagram
    participant Shell
    participant Bootstrap as app.sec.bootstrap
    participant SEC as SEC company_tickers.json
    participant DB as SQLite

    Shell->>Bootstrap: scripts/bootstrap_only.sh
    Bootstrap->>DB: init_db()
    Bootstrap->>SEC: GET /files/company_tickers.json
    SEC-->>Bootstrap: ticker directory JSON
    Bootstrap->>Bootstrap: normalize CIK, ticker, title
    Bootstrap->>DB: upsert_company for each entry
    Bootstrap-->>Shell: Loaded {ticker_count} tickers
```

### API Submission and Dispatch

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant Service
    participant DB
    participant Redis
    participant Celery

    Client->>API: POST /api/fetch {"tickers":["AAPL","MSFT"]}
    API->>API: Normalize uppercase and deduplicate
    API->>Service: submit_fetch()
    Service->>DB: Read company_metadata per ticker
    alt Unknown ticker
        Service-->>API: UnknownTickersError
        API-->>Client: 422
    else All known
        Service->>DB: Create task_groups PROCESSING
        Service->>Redis: HSET task_group:{id}
        Service->>Celery: apply_async(fetch_10k_task)
        API-->>Client: 202 task_group_id
    end
```

### Worker Fetch Pipeline

```mermaid
sequenceDiagram
    participant Worker
    participant Pipeline
    participant SEC
    participant DB
    participant PDF
    participant FS
    participant Redis

    Worker->>Pipeline: run(ticker, cik, task_group_id)
    Pipeline->>SEC: Fetch submissions JSON
    SEC-->>Pipeline: Recent and paged filing metadata
    alt No latest 10-K
        Pipeline->>DB: Increment task group failed
        Pipeline->>Redis: Increment failed
    else Cached active PDF exists
        Pipeline->>DB: Attach task_group_id and increment completed
        Pipeline->>Redis: Increment completed
    else New or changed filing
        Pipeline->>DB: Upsert filing_records DOWNLOADING
        Pipeline->>SEC: Download primary document HTML
        Pipeline->>PDF: Convert to PDF
        PDF->>FS: Write active PDF
        Pipeline->>DB: Archive older active filings
        Pipeline->>DB: Mark new filing ACTIVE
        Pipeline->>Redis: Increment completed
    end
```

### Status Polling

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant Service
    participant DB

    UI->>API: GET /api/status/{task_group_id}
    API->>Service: get_status()
    Service->>DB: Load task_groups
    Service->>DB: Load filing_records for task_group_id
    Service->>Service: Add pending/failed rows for missing filings
    Service-->>API: StatusResponse
    API-->>UI: JSON status table
```

### Daily Delta Sync

```mermaid
sequenceDiagram
    participant Beat as Celery Beat
    participant Delta as DeltaSyncService
    participant DB
    participant SEC
    participant Celery

    Beat->>Delta: run_daily_sync()
    Delta->>DB: Create sync_history row
    Delta->>DB: Read active filings
    loop active ticker
        Delta->>SEC: Browse EDGAR latest 10-K
        SEC-->>Delta: accession/date or none
        alt Latest filing is newer
            Delta->>DB: Create delta task_group
            Delta->>Celery: Enqueue fetch_10k_task
        end
    end
    Delta->>DB: Update sync_history summary
```

### Health Check

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB
    participant Redis
    participant Celery

    Client->>API: GET /health
    API->>DB: count_companies(), count_tickers()
    API->>Redis: ping()
    API->>Celery: inspect().ping()
    API-->>Client: status, sqlite, redis, celery, counts
```

## Rate Limiting and SEC Calls

Celery config applies `task_annotations={"app.tasks.*": {"rate_limit": settings.sec_rate_limit}}`, with default `SEC_RATE_LIMIT=10/s`. A single `fetch_10k_task` can perform multiple SEC HTTP calls:

| Step | SEC Request |
| --- | --- |
| Latest submission metadata | `https://data.sec.gov/submissions/CIK{cik}.json` |
| Older paged submissions, only if needed | `https://data.sec.gov/submissions/{file_name}` |
| Filing HTML download | SEC archive document URL |

The company directory bootstrap separately calls `https://www.sec.gov/files/company_tickers.json`.

## Logging

`configure_logging()` writes newline-delimited JSON to `logs/application-log.json`. API, worker, and beat services bind a `service` field. Important event names include:

| Event | Emitted By | Meaning |
| --- | --- | --- |
| `unknown_tickers_rejected` | API | Request failed validation. |
| `task_start` | Worker | Worker began a ticker fetch. |
| `submissions_fetch` | Worker | SEC submissions lookup completed. |
| `cache_hit` / `cache_miss` | Worker | Reused or generated PDF. |
| `html_download` | Worker | Primary document downloaded. |
| `pdf_convert` | Worker | PDF written. |
| `archival_move` | Worker | Older active PDF moved to archive. |
| `task_complete` | Worker | Ticker completed. |
| `task_failed` | Worker | Ticker failed. |

## Filesystem Layout

```text
data/
  sec_pipeline.db
  active/{TICKER}/10-K/{YEAR}/{TICKER}_10-K_{filing_date}.pdf
  archive/{TICKER}/10-K/{YEAR}/{TICKER}_10-K_{filing_date}_archived_{timestamp}.pdf
logs/
  application-log.json
```

## Security and Operational Notes

- SEC requires a meaningful User-Agent. Set `ORG_NAME` and `CONTACT_EMAIL` in `.env` before live calls.
- Redis is configured as a local broker/backend by default. Do not expose it publicly without authentication and network controls.
- SQLite and generated PDFs are local artifacts. Treat them as application data and exclude them from Git commits.
- Logs may contain ticker symbols, SEC URLs, file paths, exception messages, and task IDs. Avoid logging secrets in `.env`.
- The API binds to `127.0.0.1` by default via scripts. Binding to `0.0.0.0` should be a conscious deployment decision.
- Archived PDF serving is not implemented yet; `/api/files/{ticker}/archive/{accession_number}` returns `501`.

## Test and Quality Coverage

The repo includes focused tests under `tests/`:

| Test File | Coverage |
| --- | --- |
| `tests/test_api.py` | Health, fetch validation, dispatching, status, latest file, history. |
| `tests/test_worker.py` | Fetch pipeline, cache hit, archive behavior, failure behavior, dispatch. |
| `tests/test_delta.py` | Delta URL, parser, newer filing dispatch, sync history. |
| `tests/test_sec.py` | SEC parsing/client behavior. |
| `tests/test_db.py` | Database/repository behavior. |
| `tests/test_ui.py` | UI parsing/client support behavior. |

Run:

```bash
uv run ruff check .
uv run pytest
scripts/check_native_deps.sh
```

