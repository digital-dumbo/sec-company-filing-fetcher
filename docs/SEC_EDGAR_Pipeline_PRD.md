# PRD: SEC EDGAR Async Financial Data Pipeline
**Version**: 1.2.0  
**Status**: Engineering-Ready  
**Authors**: Principal Software Architect / Senior Technical PM  
**Last Updated**: 2026-06-14  
**Changelog**:  
- v1.1.0 — Removed Elasticsearch; replaced with SQLite FTS5.  
- v1.2.0 — Added structured JSON logging with per-step timing (`application-log.json`); `uv` for dependency management; local dev shell scripts for each service; Ruff linting rules.

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Goals & Success Metrics](#2-goals--success-metrics)
3. [System Architecture](#3-system-architecture)
4. [External API Contracts](#4-external-api-contracts)
5. [Database Schema](#5-database-schema)
6. [Functional Requirements](#6-functional-requirements)
7. [Async Queue & Throttling Design](#7-async-queue--throttling-design)
8. [Sequence Diagrams](#8-sequence-diagrams)
9. [API Endpoint Specification](#9-api-endpoint-specification)
10. [UI / Interaction Model](#10-ui--interaction-model)
11. [Error Handling & Retry Policy](#11-error-handling--retry-policy)
12. [File Storage Layout](#12-file-storage-layout)
13. [Structured Logging Specification](#13-structured-logging-specification)
14. [Dependency Management (uv)](#14-dependency-management-uv)
15. [Local Development Shell Scripts](#15-local-development-shell-scripts)
16. [Code Quality (Ruff)](#16-code-quality-ruff)
17. [Configuration & Environment Variables](#17-configuration--environment-variables)
18. [Project Directory Structure](#18-project-directory-structure)
19. [Agentic Coding Hints](#19-agentic-coding-hints)

---

## 1. Executive Summary

This document specifies the design for an **asynchronous financial data pipeline** that extracts, converts, and archives SEC EDGAR 10-K annual filings for a configurable list of companies. The system handles multi-company concurrent requests without blocking the user interface, enforces SEC rate limits via a Celery task queue, and provides real-time progress feedback.

### Core Responsibilities
- Bootstrap a global company directory (Ticker → CIK mapping) from SEC on startup.
- Fetch the latest 10-K filing for any given ticker on demand.
- Convert SEC HTML filings to standardised PDF documents.
- Manage active/archive file lifecycle with full audit trail.
- Run a daily delta sync to detect and ingest newly published 10-Ks.

---

## 2. Goals & Success Metrics

| Goal | Metric | Target |
|---|---|---|
| Non-blocking user experience | Time-to-acknowledgement for batch request | < 500 ms |
| SEC compliance | Outbound requests to sec.gov | ≤ 10 RPS at all times |
| Pipeline reliability | Task success rate | ≥ 99% (with retries) |
| Freshness | Max delay to detect a new 10-K after SEC publication | ≤ 24 hours |
| Query speed | Metadata lookup latency (SQLite indexed query) | < 50 ms p99 |

### Non-Goals
- Real-time streaming of SEC filings (daily batch is sufficient).
- Fetching form types other than 10-K (extensible but out of scope v1).
- User authentication / multi-tenancy (single-tenant v1).

---

## 3. System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        CLIENT LAYER                             │
│              Gradio UI  ──or──  REST Client                     │
└──────────────────────────┬──────────────────────────────────────┘
                           │ HTTP
┌──────────────────────────▼──────────────────────────────────────┐
│                      API LAYER (FastAPI)                         │
│  POST /api/fetch   GET /api/status/{id}   GET /api/files/{id}   │
└──────────┬──────────────────────────────────────────────────────┘
           │ enqueue tasks
┌──────────▼──────────────────────────────────────────────────────┐
│                  MESSAGE BROKER (Redis)                          │
│   Queue: throttled_api   |   KV store: CIK map, rate counters   │
└──────────┬──────────────────────────────────────────────────────┘
           │ consume
┌──────────▼──────────────────────────────────────────────────────┐
│               WORKER LAYER (Celery)                              │
│  Workers: 10 concurrent  |  Beat: daily delta sync scheduler     │
│  Tasks: fetch_10k  │  convert_to_pdf  │  archive_document       │
└──────────┬──────────────────┬──────────────────────────────────-┘
           │                  │
┌──────────▼──────────────────────────────────────────────────────┐
│  SQLite DB (state/audit/FTS5 search)                            │
│  Tables: company_metadata, filing_records, task_groups,         │
│          sync_history  │  FTS5: filing_search                   │
└──────────┬──────────────────────────────────────────────────────┘
           │
┌──────────▼──────────────────────────────────────────────────────┐
│  LOCAL FILESYSTEM  /data/active/  and  /data/archive/           │
└─────────────────────────────────────────────────────────────────┘
```

### Tech Stack

| Layer | Technology | Version | Notes |
|---|---|---|---|
| API Framework | FastAPI | ≥ 0.111 | |
| UI (optional) | Gradio | ≥ 4.x | |
| Task Queue | Celery | ≥ 5.3 | |
| Scheduler | Celery Beat | bundled with Celery | |
| Message Broker | Redis | ≥ 7.0 | Also used as KV store for CIK map |
| Relational Store | SQLite | ≥ 3.39 (via SQLAlchemy) | Includes FTS5 for full-text search |
| ~~Search Index~~ | ~~Elasticsearch~~ | ~~removed~~ | Replaced by SQLite FTS5 — no separate service needed |
| HTTP Client | httpx (async) | ≥ 0.27 | |
| HTML→PDF | WeasyPrint | ≥ 61 | Swap for Playwright if rendering quality matters |
| ORM | SQLAlchemy | ≥ 2.0 | |
| Structured Logging | structlog | ≥ 24.x | JSON output to `logs/application-log.json` |
| Dependency Manager | uv | ≥ 0.4 | Replaces pip + virtualenv; uses `pyproject.toml` |
| Linter / Formatter | Ruff | ≥ 0.4 | Replaces flake8, isort, black in one tool |

---

## 4. External API Contracts

All requests to `sec.gov` and `data.sec.gov` **must** include the header:
```
User-Agent: <YourOrgName> <contact-email>
Accept-Encoding: gzip, deflate
```

### 4.1 Global Company Directory

```
GET https://www.sec.gov/files/company_tickers.json
```

**Response shape** (truncated):
```json
{
  "0": { "cik_str": 320193,  "ticker": "AAPL", "title": "Apple Inc." },
  "1": { "cik_str": 1326801, "ticker": "META", "title": "Meta Platforms Inc." }
}
```

**Normalisation rules**:
- Pad `cik_str` to 10 digits with leading zeros → `CIK0000320193`
- Uppercase `ticker`
- Store as Redis hash `cik_map:{TICKER}` → `{"cik": "0000320193", "name": "Apple Inc."}`

---

### 4.2 Submissions API

```
GET https://data.sec.gov/submissions/CIK{10-digit-padded-cik}.json
```

**Response shape** (relevant fields only):
```json
{
  "cik": "320193",
  "name": "Apple Inc.",
  "filings": {
    "recent": {
      "accessionNumber":      ["0000320193-24-000123", ...],
      "filingDate":           ["2024-11-01", ...],
      "form":                 ["10-K", "10-Q", ...],
      "primaryDocument":      ["aapl-20240928.htm", ...],
      "primaryDocDescription":["10-K", ...]
    },
    "files": [
      { "name": "CIK0000320193-submissions-001.json", "filingCount": 40 }
    ]
  }
}
```

**Extraction logic**: iterate `form[]` array, find first index `i` where `form[i] == "10-K"`. Extract `accessionNumber[i]`, `filingDate[i]`, `primaryDocument[i]`.

**Pagination**: if the target 10-K is not in `filings.recent`, fetch each entry in `filings.files[]` from `https://data.sec.gov/submissions/{name}` until found.

---

### 4.3 Document Archive

```
GET https://www.sec.gov/Archives/edgar/data/{cik_no_leading_zeros}/{accessionNumber_no_dashes}/{primaryDocument}
```

**URL construction**:
```python
cik_plain        = str(int(cik))                     # "320193"
acc_clean        = accession_number.replace("-", "")  # "000032019324000123"
doc_url          = f"https://www.sec.gov/Archives/edgar/data/{cik_plain}/{acc_clean}/{primary_doc}"
```

**Content-Type**: `text/html` (SEC filings are HTML documents).

---

### 4.4 Daily Delta Feed

```
GET https://www.sec.gov/cgi-bin/browse-edgar
  ?company={company_name}
  &CIK={cik}
  &type=10-K
  &owner=only
  &count=1
  &action=getcurrent
```

**Response**: XML/HTML page. Parse for the most recent filing date and accession number. Compare against SQLite `filing_date` for that company. If newer → trigger ingestion pipeline.

---

## 5. Database Schema

### 5.1 SQLite (via SQLAlchemy ORM)

#### Table: `company_metadata`
Bootstrapped from `company_tickers.json` at startup.

```sql
CREATE TABLE company_metadata (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    cik          TEXT NOT NULL UNIQUE,      -- "0000320193" (10-digit padded)
    ticker       TEXT NOT NULL UNIQUE,      -- "AAPL"
    company_name TEXT NOT NULL,             -- "Apple Inc."
    created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_company_ticker ON company_metadata(ticker);
CREATE INDEX idx_company_cik    ON company_metadata(cik);
```

---

#### Table: `filing_records`
One row per unique filing fetched by the pipeline.

```sql
CREATE TABLE filing_records (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT NOT NULL,
    cik                 TEXT NOT NULL,
    form_type           TEXT NOT NULL DEFAULT '10-K',
    filing_date         DATE NOT NULL,           -- "2024-11-01"
    fiscal_year_end     DATE,                    -- derived from primaryDocument filename or filingDate
    accession_number    TEXT NOT NULL UNIQUE,    -- "0000320193-24-000123"
    primary_document    TEXT NOT NULL,           -- "aapl-20240928.htm"
    source_url          TEXT NOT NULL,           -- full archive URL
    status              TEXT NOT NULL            -- PENDING | DOWNLOADING | CONVERTING | ACTIVE | ARCHIVED | FAILED
                        CHECK(status IN ('PENDING','DOWNLOADING','CONVERTING','ACTIVE','ARCHIVED','FAILED')),
    active_pdf_path     TEXT,                    -- absolute local path when ACTIVE
    archived_pdf_path   TEXT,                    -- absolute local path when ARCHIVED
    file_size_bytes     INTEGER,
    retry_count         INTEGER DEFAULT 0,
    last_error          TEXT,
    task_id             TEXT,                    -- Celery task ID
    task_group_id       TEXT,                    -- batch group ID from API request
    created_at          DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at          DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_filing_ticker  ON filing_records(ticker);
CREATE INDEX idx_filing_status  ON filing_records(status);
CREATE INDEX idx_filing_group   ON filing_records(task_group_id);
CREATE INDEX idx_filing_date    ON filing_records(filing_date DESC);
```

---

#### Table: `task_groups`
Tracks batch API requests for the `/api/status/{task_group_id}` endpoint.

```sql
CREATE TABLE task_groups (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    task_group_id  TEXT NOT NULL UNIQUE,   -- UUID4
    tickers        TEXT NOT NULL,           -- JSON array: '["AAPL","META"]'
    total          INTEGER NOT NULL,
    completed      INTEGER DEFAULT 0,
    failed         INTEGER DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'PENDING'
                   CHECK(status IN ('PENDING','PROCESSING','COMPLETED','PARTIAL_FAILURE','FAILED')),
    created_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
    completed_at   DATETIME
);
```

---

#### Table: `sync_history`
Audit log for daily delta sync runs.

```sql
CREATE TABLE sync_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at          DATETIME DEFAULT CURRENT_TIMESTAMP,
    tickers_checked INTEGER DEFAULT 0,
    new_filings     INTEGER DEFAULT 0,
    errors          INTEGER DEFAULT 0,
    duration_secs   REAL,
    notes           TEXT
);
```

---

### 5.2 SQLite FTS5 Virtual Table

Replaces Elasticsearch entirely for search. SQLite's built-in FTS5 extension handles full-text search on company names and filing metadata with zero additional infrastructure.

```sql
-- Full-text search virtual table backed by filing_records
CREATE VIRTUAL TABLE filing_search USING fts5(
    ticker,
    company_name,
    form_type,
    filing_date,
    status,
    accession_number,
    content='filing_records',
    content_rowid='id'
);

-- Triggers to keep FTS index in sync with filing_records
CREATE TRIGGER filing_records_ai AFTER INSERT ON filing_records BEGIN
    INSERT INTO filing_search(rowid, ticker, company_name, form_type, filing_date, status, accession_number)
    VALUES (new.id, new.ticker,
            (SELECT company_name FROM company_metadata WHERE cik = new.cik),
            new.form_type, new.filing_date, new.status, new.accession_number);
END;

CREATE TRIGGER filing_records_au AFTER UPDATE ON filing_records BEGIN
    INSERT INTO filing_search(filing_search, rowid, ticker, company_name, form_type, filing_date, status, accession_number)
    VALUES ('delete', old.id, old.ticker,
            (SELECT company_name FROM company_metadata WHERE cik = old.cik),
            old.form_type, old.filing_date, old.status, old.accession_number);
    INSERT INTO filing_search(rowid, ticker, company_name, form_type, filing_date, status, accession_number)
    VALUES (new.id, new.ticker,
            (SELECT company_name FROM company_metadata WHERE cik = new.cik),
            new.form_type, new.filing_date, new.status, new.accession_number);
END;

CREATE TRIGGER filing_records_ad AFTER DELETE ON filing_records BEGIN
    INSERT INTO filing_search(filing_search, rowid, ticker, company_name, form_type, filing_date, status, accession_number)
    VALUES ('delete', old.id, old.ticker,
            (SELECT company_name FROM company_metadata WHERE cik = old.cik),
            old.form_type, old.filing_date, old.status, old.accession_number);
END;
```

**Example queries**:
```sql
-- Search filings by company name fragment
SELECT r.* FROM filing_records r
JOIN filing_search fs ON r.id = fs.rowid
WHERE filing_search MATCH 'apple'
ORDER BY r.filing_date DESC;

-- All ACTIVE filings for a ticker (standard index, no FTS needed)
SELECT * FROM filing_records WHERE ticker = 'AAPL' AND status = 'ACTIVE';

-- Filings in a date range
SELECT * FROM filing_records
WHERE filing_date BETWEEN '2023-01-01' AND '2024-12-31'
ORDER BY filing_date DESC;
```

**Why this is sufficient**: The query patterns in this pipeline are structured lookups (by ticker, status, date range) — not fuzzy full-text search across document bodies. SQLite indexed columns handle all structured queries in microseconds. FTS5 handles the rare company name search. No JVM, no index shards, no separate service.

---

### 5.3 Redis Key Schema

| Key Pattern | Type | TTL | Purpose |
|---|---|---|---|
| `cik_map:{TICKER}` | Hash (`cik`, `name`) | None (permanent) | Ticker → CIK fast lookup |
| `rate_limit:sec_api` | String (counter) | 1s rolling window | RPS tracking (optional Lua script) |
| `task_group:{UUID}` | Hash (`total`, `completed`, `failed`, `status`) | 24h | Live progress state |
| `bootstrap:done` | String (`"1"`) | None | Prevents duplicate bootstrap on restart |

---

## 6. Functional Requirements

### FR-1: System Bootstrap

**Trigger**: Application startup (FastAPI `lifespan` event / Celery worker `worker_init` signal).

**Steps**:
1. Check Redis key `bootstrap:done`. If present and SQLite `company_metadata` row count > 0, skip.
2. `GET https://www.sec.gov/files/company_tickers.json` with User-Agent header.
3. Parse response: for each entry, normalise CIK to 10-digit padded string.
4. Bulk-upsert into SQLite `company_metadata` (use `INSERT OR REPLACE`).
5. Pipeline-set into Redis: `HSET cik_map:{TICKER} cik {CIK} name {NAME}` for all entries.
6. Set Redis key `bootstrap:done = 1`.
7. Log completion: total companies loaded, duration.

**Error handling**: If SEC returns non-200, retry up to 3 times with exponential backoff (2s, 4s, 8s). If all retries fail, abort startup with a fatal log and raise `SystemExit`.

---

### FR-2: On-Demand 10-K Ingestion

**Trigger**: `POST /api/fetch` with body `{"tickers": ["AAPL", "META", ...]}`.

**Steps**:
1. Validate each ticker exists in Redis (`cik_map:{TICKER}`). Return 422 for unknown tickers with list of invalid entries.
2. Generate a UUID4 `task_group_id`.
3. Insert a row into `task_groups` with `total = len(tickers)`, `status = PENDING`.
4. Set Redis hash `task_group:{task_group_id}` with `total`, `completed=0`, `failed=0`, `status=PROCESSING`.
5. For each ticker, dispatch a `fetch_10k_task` Celery task to the `throttled_api` queue, passing `ticker`, `cik`, `task_group_id`.
6. Return HTTP `202 Accepted` with `{"task_group_id": "<uuid>"}` immediately.

---

### FR-3: Fetch & Convert Single 10-K (Celery Task)

**Task name**: `tasks.fetch_10k_task`  
**Queue**: `throttled_api`

**Steps**:
1. Insert/update `filing_records` row with `status = PENDING`.
2. `GET` Submissions API for the company's CIK. Parse to find the latest 10-K fields.
3. Update row: `status = DOWNLOADING`, populate `accession_number`, `filing_date`, `primary_document`, `source_url`.
4. **Cache check**: query SQLite for existing `ACTIVE` record with same `ticker` + same `accession_number`. If found and PDF file exists on disk → skip download, update task group progress, return early.
5. Download the filing HTML from the archive URL.
6. Update row: `status = CONVERTING`.
7. Convert HTML → PDF using WeasyPrint. Save to `/data/active/{ticker}/10-K/{year}/{ticker}_10-K_{filing_date}.pdf`.
8. **Archival check**: if another `ACTIVE` record exists for the same `ticker` (different accession), move its PDF to `/data/archive/...`, update that record's `status = ARCHIVED`, `archived_pdf_path`.
9. Update current row: `status = ACTIVE`, `active_pdf_path`, `file_size_bytes`.
10. SQLite FTS5 triggers auto-update `filing_search` index on the row update — no explicit action needed.
11. Increment `task_group:{task_group_id}` → `completed` in Redis. Update `task_groups` SQLite row.
12. Check if `completed + failed == total` → set `status = COMPLETED` or `PARTIAL_FAILURE`.

---

### FR-4: Daily Delta Sync

**Trigger**: Celery Beat schedule — daily at `02:00 UTC` (configurable via env).

**Steps**:
1. Insert row into `sync_history` with `run_at = now`.
2. Load all distinct `ticker` values from `filing_records` where `status = ACTIVE`.
3. For each ticker, dispatch `delta_check_task` to `throttled_api` queue.
4. Each `delta_check_task`:
   a. Fetch the EDGAR current feed URL (see §4.4) for the ticker.
   b. Parse the most recent 10-K filing date from the XML/HTML response.
   c. Compare against `filing_date` in SQLite for the ticker's ACTIVE record.
   d. If newer filing found → dispatch `fetch_10k_task` for that ticker (which handles archival automatically via FR-3).
5. Update `sync_history` row with totals and duration on completion.

---

### FR-5: Status Polling

**Endpoint**: `GET /api/status/{task_group_id}`

**Logic**:
1. Read Redis hash `task_group:{task_group_id}` for real-time counts (primary, low latency).
2. If Redis key expired, fall back to SQLite `task_groups` table.
3. Join with `filing_records` to return per-ticker detail.

**Response**:
```json
{
  "task_group_id": "uuid",
  "status": "PROCESSING",
  "total": 3,
  "completed": 2,
  "failed": 0,
  "results": [
    {
      "ticker": "AAPL",
      "status": "ACTIVE",
      "filing_date": "2024-11-01",
      "pdf_url": "/api/files/AAPL/latest"
    },
    {
      "ticker": "META",
      "status": "CONVERTING"
    }
  ]
}
```

---

### FR-6: File Serving

**Endpoint**: `GET /api/files/{ticker}/latest`

Resolves the `active_pdf_path` from SQLite for the given ticker and streams the PDF using FastAPI `FileResponse`.

---

## 7. Async Queue & Throttling Design

### Why Not `time.sleep()`?

`time.sleep()` blocks a worker thread entirely, wasting concurrency capacity. With 10 workers each sleeping 0.1s per request, throughput collapses to 1 RPS instead of 10.

### Celery Configuration

```python
# celery_app.py
from celery import Celery

app = Celery("sec_pipeline", broker="redis://localhost:6379/0")

app.conf.update(
    task_queues={
        "throttled_api": {
            "exchange": "throttled_api",
            "routing_key": "throttled_api",
        }
    },
    task_routes={"tasks.*": {"queue": "throttled_api"}},

    # Rate limit: 10 tasks per second across all workers on this queue
    task_annotations={"tasks.*": {"rate_limit": "10/s"}},

    # Disable prefetch so rate limit is applied per-task, not per-batch
    worker_prefetch_multiplier=1,

    # Celery Beat schedule
    beat_schedule={
        "daily-delta-sync": {
            "task": "tasks.run_daily_sync",
            "schedule": crontab(hour=2, minute=0),   # 02:00 UTC
        }
    },
    timezone="UTC",
)
```

### Worker Launch Command

```bash
# Start 10 concurrent workers on the throttled queue
celery -A celery_app worker \
  --queues=throttled_api \
  --concurrency=10 \
  --worker-prefetch-multiplier=1 \
  --loglevel=info

# Start Beat scheduler (separate process)
celery -A celery_app beat --loglevel=info
```

### How 10 RPS is Achieved Without Blocking

- `rate_limit = "10/s"` is enforced by Celery's internal token-bucket mechanism at the worker level.
- With `--concurrency=10` and `--worker-prefetch-multiplier=1`, up to 10 tasks run truly in parallel.
- Celery's rate limiter spaces out task starts so the aggregate cluster never exceeds 10 dispatches/second to `sec.gov`.
- No `sleep()` calls anywhere in task code.

---

## 8. Sequence Diagrams

### 8.1 On-Demand Ingestion Flow

```
Client          FastAPI         Redis          Celery Worker       SEC API        SQLite
  │                │               │                  │               │              │
  │ POST /api/fetch│               │                  │               │              │
  │ ["AAPL","META"]│               │                  │               │              │
  │───────────────>│               │                  │               │              │
  │                │ HSET          │                  │               │              │
  │                │ task_group:X  │                  │               │              │
  │                │──────────────>│                  │               │              │
  │                │ enqueue tasks │                  │               │              │
  │                │──────────────────────────────────>               │              │
  │ 202 {group_id} │               │                  │               │              │
  │<───────────────│               │                  │               │              │
  │                │               │                  │               │              │
  │ [Worker picks up fetch_10k_task for AAPL]         │               │              │
  │                │               │                  │               │              │
  │                │               │                  │ GET submissions│              │
  │                │               │                  │──────────────>│              │
  │                │               │                  │ 200 JSON      │              │
  │                │               │                  │<──────────────│              │
  │                │               │                  │               │              │
  │                │               │                  │ Parse 10-K metadata          │
  │                │               │                  │──────────────────────────────>│ INSERT filing_records
  │                │               │                  │               │              │
  │                │               │                  │ GET archive HTML              │
  │                │               │                  │──────────────>│              │
  │                │               │                  │ 200 HTML      │              │
  │                │               │                  │<──────────────│              │
  │                │               │                  │               │              │
  │                │               │                  │ WeasyPrint → PDF              │
  │                │               │                  │ Check for existing ACTIVE     │
  │                │               │                  │───────────────────────────────>│ UPDATE old→ARCHIVED
  │                │               │                  │ Save PDF to /data/active/     │
  │                │               │                  │───────────────────────────────>│ UPDATE status=ACTIVE
  │                │               │                  │ (FTS5 triggers auto-sync)     │
  │                │               │                  │               │               │
  │                │               │ HINCRBY completed│               │              │
  │                │               │<─────────────────│               │              │
  │                │               │                  │               │              │
  │ GET /api/status/X              │                  │               │              │
  │───────────────>│               │                  │               │              │
  │                │ HGETALL       │                  │               │              │
  │                │──────────────>│                  │               │              │
  │                │ {completed:1} │                  │               │              │
  │                │<──────────────│                  │               │              │
  │ {status:PROCESSING,completed:1}│                  │               │              │
  │<───────────────│               │                  │               │              │
```

---

### 8.2 Daily Delta Sync Flow

```
Celery Beat     run_daily_sync     throttled_api     delta_check_task    fetch_10k_task
     │                │                  │                   │                  │
     │ trigger 02:00  │                  │                   │                  │
     │───────────────>│                  │                   │                  │
     │                │ load active      │                   │                  │
     │                │ tickers (SQLite) │                   │                  │
     │                │                  │                   │                  │
     │                │ enqueue delta_check per ticker       │                  │
     │                │─────────────────>│                   │                  │
     │                │                  │ [rate limited 10/s]                  │
     │                │                  │──────────────────>│                  │
     │                │                  │                   │ GET browse-edgar │
     │                │                  │                   │─────────────────>SEC
     │                │                  │                   │<─────────────────│
     │                │                  │                   │                  │
     │                │                  │                   │ Compare dates    │
     │                │                  │                   │ [new filing?]    │
     │                │                  │                   │──── YES ────────>│
     │                │                  │                   │                  │ full pipeline
     │                │                  │                   │                  │ (FR-3 steps)
     │                │                  │                   │                  │
     │                │ update sync_history (SQLite)         │                  │
     │                │<─────────────────────────────────────│                  │
```

---

## 9. API Endpoint Specification

### `POST /api/fetch`

**Description**: Submit a batch of tickers for 10-K ingestion.

**Request**:
```json
{
  "tickers": ["AAPL", "META", "GOOGL"]
}
```

**Response** `202 Accepted`:
```json
{
  "task_group_id": "3f7a1b2c-4d5e-6f7a-8b9c-0d1e2f3a4b5c",
  "message": "Processing 3 tickers. Poll /api/status/{task_group_id} for updates."
}
```

**Error** `422 Unprocessable Entity`:
```json
{
  "detail": "Unknown tickers: ['ZZZZ']. Ensure tickers exist in SEC directory."
}
```

---

### `GET /api/status/{task_group_id}`

**Response** `200 OK`:
```json
{
  "task_group_id": "3f7a1b2c-...",
  "status": "PROCESSING",
  "total": 3,
  "completed": 2,
  "failed": 0,
  "results": [
    {
      "ticker": "AAPL",
      "status": "ACTIVE",
      "filing_date": "2024-11-01",
      "fiscal_year": "2024",
      "pdf_download_url": "/api/files/AAPL/latest"
    },
    {
      "ticker": "META",
      "status": "CONVERTING",
      "filing_date": null,
      "pdf_download_url": null
    },
    {
      "ticker": "GOOGL",
      "status": "ACTIVE",
      "filing_date": "2024-10-30",
      "pdf_download_url": "/api/files/GOOGL/latest"
    }
  ]
}
```

**Error** `404 Not Found` if `task_group_id` unknown.

---

### `GET /api/files/{ticker}/latest`

Streams the active PDF for the given ticker.

**Response**: `200 OK`, `Content-Type: application/pdf`, `Content-Disposition: attachment; filename="{ticker}_10-K_{date}.pdf"`

**Error** `404 Not Found` if no active filing exists.

---

### `GET /api/files/{ticker}/history`

Returns all ARCHIVED and ACTIVE filings for a ticker.

**Response**:
```json
{
  "ticker": "AAPL",
  "filings": [
    { "accession_number": "...", "filing_date": "2024-11-01", "status": "ACTIVE",   "pdf_url": "/api/files/AAPL/latest" },
    { "accession_number": "...", "filing_date": "2023-11-02", "status": "ARCHIVED", "pdf_url": "/api/files/AAPL/archive/0000320193-23-000077" }
  ]
}
```

---

### `GET /health`

Returns system health including datastore connectivity.

**Response**:
```json
{
  "status": "ok",
  "redis": "connected",
  "sqlite": "connected",
  "company_count": 11000,
  "bootstrap_complete": true
}
```

---

## 10. UI / Interaction Model

### Gradio Interface (if used instead of REST client)

**Components**:
1. **Ticker Input**: `gr.Textbox(placeholder="AAPL, META, GOOGL", label="Company Tickers")`
2. **Submit Button**: triggers `POST /api/fetch` and stores returned `task_group_id`.
3. **Progress Bar**: `gr.Progress()` — polls `GET /api/status/{id}` every 2 seconds via `gr.Timer`.
4. **Results Table**: `gr.Dataframe` populated on completion with ticker, filing date, download link.
5. **Download Buttons**: dynamically rendered per completed ticker.

**State machine**:
- Submit → show progress bar, disable submit button.
- Poll every 2s; update progress bar `completed / total`.
- On `status == COMPLETED` or `PARTIAL_FAILURE`: hide progress bar, show results table, re-enable button.

---

## 11. Error Handling & Retry Policy

### 11.1 Exponential Backoff Configuration (Celery)

```python
@app.task(
    bind=True,
    max_retries=4,
    default_retry_delay=2,          # base delay in seconds
    autoretry_for=(httpx.HTTPStatusError, httpx.TimeoutException),
    retry_backoff=True,             # 2s, 4s, 8s, 16s
    retry_backoff_max=60,           # cap at 60s
    retry_jitter=True,              # add random jitter to prevent thundering herd
)
def fetch_10k_task(self, ticker, cik, task_group_id):
    ...
```

### 11.2 Error Scenarios

| Scenario | HTTP Code | Action |
|---|---|---|
| SEC API timeout | — (httpx.TimeoutException) | Retry with backoff (max 4 retries) |
| SEC 5xx Server Error | 500–599 | Retry with backoff (max 4 retries) |
| SEC 429 Rate Limited | 429 | Retry with backoff + double delay |
| SEC 404 (doc not found) | 404 | Mark `status = FAILED`, log `last_error = "Primary document not found at archive URL"`, do NOT retry |
| SEC 403 (missing User-Agent) | 403 | Raise `ConfigurationError`, alert, do NOT retry (fix config) |
| WeasyPrint conversion failure | — | Retry once; if fails again mark `status = FAILED` |
| Redis unavailable | — | FastAPI returns 503; Celery task enters retry queue with 30s delay |
| SQLite FTS5 sync failure | — | Log warning; FTS index can be rebuilt offline via `INSERT INTO filing_search(filing_search) VALUES('rebuild')` — do NOT fail the pipeline task |

### 11.3 Dead Letter Queue

After `max_retries` exhausted:
- Update `filing_records.status = FAILED`, `last_error = <exception message>`, `retry_count = max_retries`.
- Increment `task_groups.failed`.
- Route task to Celery dead-letter queue `failed_tasks` for manual inspection.
- Emit a log event at `ERROR` level with full context.

### 11.4 HTTP Client Configuration

```python
# sec_client.py
import httpx

SEC_HEADERS = {
    "User-Agent": f"{settings.ORG_NAME} {settings.CONTACT_EMAIL}",
    "Accept-Encoding": "gzip, deflate",
}

async def get_sec(url: str) -> httpx.Response:
    async with httpx.AsyncClient(
        headers=SEC_HEADERS,
        timeout=httpx.Timeout(connect=5.0, read=30.0, write=5.0, pool=5.0),
        follow_redirects=True,
    ) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response
```

---

## 12. File Storage Layout

```
/data/
├── active/
│   ├── AAPL/
│   │   └── 10-K/
│   │       └── 2024/
│   │           └── AAPL_10-K_2024-11-01.pdf
│   ├── META/
│   │   └── 10-K/
│   │       └── 2024/
│   │           └── META_10-K_2024-10-31.pdf
│   └── ...
└── archive/
    ├── AAPL/
    │   └── 10-K/
    │       └── 2023/
    │           └── AAPL_10-K_2023-11-02_archived_20241102T020045Z.pdf
    └── ...
```

**Filename conventions**:
- Active: `{TICKER}_{FORM_TYPE}_{FILING_DATE}.pdf`
- Archive: `{TICKER}_{FORM_TYPE}_{FILING_DATE}_archived_{ISO8601_TIMESTAMP}.pdf`

**Path derivation logic** (Python):
```python
from pathlib import Path
from datetime import datetime, timezone

def active_pdf_path(ticker, form_type, filing_date) -> Path:
    year = filing_date[:4]
    fname = f"{ticker}_{form_type}_{filing_date}.pdf"
    return Path(f"/data/active/{ticker}/{form_type}/{year}/{fname}")

def archive_pdf_path(ticker, form_type, filing_date) -> Path:
    year = filing_date[:4]
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    fname = f"{ticker}_{form_type}_{filing_date}_archived_{ts}.pdf"
    return Path(f"/data/archive/{ticker}/{form_type}/{year}/{fname}")
```

---

## 13. Structured Logging Specification

All application events write to **`logs/application-log.json`** in **JSON Lines** format (one JSON object per line). This makes it trivially greppable (`grep '"step":"pdf_convert"' logs/application-log.json`), parseable with `jq`, and ingestible by any log aggregator later.

### 13.1 Log Schema

Every log line shares this base envelope:

```json
{
  "timestamp":     "2026-06-14T02:03:45.123456Z",
  "level":         "info",
  "service":       "worker",
  "step":          "pdf_convert",
  "ticker":        "AAPL",
  "task_id":       "celery-uuid-...",
  "task_group_id": "3f7a1b2c-...",
  "duration_ms":   4312,
  "message":       "PDF conversion complete",
  "error":         null
}
```

| Field | Type | Always Present | Description |
|---|---|---|---|
| `timestamp` | ISO-8601 UTC | ✅ | Microsecond precision |
| `level` | `debug` / `info` / `warning` / `error` / `critical` | ✅ | |
| `service` | `api` / `worker` / `beat` / `bootstrap` | ✅ | Which process emitted this |
| `step` | string (see §13.2) | ✅ | Named pipeline step |
| `ticker` | string | if applicable | Company ticker being processed |
| `task_id` | string | if in Celery task | Celery task UUID |
| `task_group_id` | string | if in batch | Batch request UUID |
| `duration_ms` | integer | if timed step | Wall-clock ms for the step |
| `message` | string | ✅ | Human-readable summary |
| `error` | string or null | ✅ | Exception type + message on failures |
| `extra` | object | optional | Any step-specific context (e.g. `{"url": "...", "status_code": 200}`) |

---

### 13.2 Named Steps & Timing Requirements

Timing (`duration_ms`) is **mandatory** for I/O-bound and compute-heavy steps, optional for fast in-memory operations.

| `step` value | When Logged | Time It? | Notes |
|---|---|---|---|
| `bootstrap_start` | Before fetching `company_tickers.json` | — | |
| `bootstrap_fetch` | After SEC response received | ✅ | Time the HTTP call only |
| `bootstrap_redis_load` | After Redis pipeline flush | ✅ | Time the bulk HSET |
| `bootstrap_sqlite_load` | After SQLite bulk upsert | ✅ | |
| `bootstrap_complete` | After all bootstrap done | ✅ | Total bootstrap duration |
| `task_start` | Entry point of `fetch_10k_task` | — | |
| `submissions_fetch` | After SEC submissions JSON received | ✅ | HTTP call duration |
| `cache_hit` | If existing ACTIVE record found — skip | — | Log at `info`, no download |
| `cache_miss` | No matching ACTIVE record — proceed | — | |
| `html_download` | After filing HTML downloaded | ✅ | HTTP call + bytes received |
| `pdf_convert` | After WeasyPrint finishes | ✅ | Often the slowest step (2–15s) |
| `archival_move` | After old PDF moved to archive dir | ✅ | File I/O duration |
| `db_update` | After SQLite row updated | ✅ | |
| `task_complete` | Task finished successfully | ✅ | Total task wall-clock |
| `task_retry` | Task entering retry | — | Log retry count + delay |
| `task_failed` | Task exhausted retries | — | Always `error` level |
| `delta_check` | After feed URL fetched and compared | ✅ | |
| `delta_new_filing` | New 10-K detected in delta sync | — | |
| `daily_sync_start` | Beat triggers `run_daily_sync` | — | |
| `daily_sync_complete` | All delta tasks dispatched | ✅ | Total sync dispatch duration |

---

### 13.3 Implementation Pattern (structlog)

```python
# app/core/logging.py
import logging
import sys
from pathlib import Path
import structlog
from app.core.config import settings

def configure_logging() -> None:
    Path(settings.LOG_DIR).mkdir(parents=True, exist_ok=True)
    log_file = Path(settings.LOG_DIR) / "application-log.json"

    # JSON renderer for file output
    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(
            file=open(log_file, "a", buffering=1)  # line-buffered
        ),
    )

    # Also stream INFO+ to stdout for Docker/terminal visibility
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
```

**Usage in tasks**:

```python
# celery_app/tasks/fetch_task.py
import time
import structlog

log = structlog.get_logger().bind(service="worker")

@app.task(bind=True, ...)
def fetch_10k_task(self, ticker: str, cik: str, task_group_id: str) -> None:
    task_log = log.bind(ticker=ticker, task_id=self.request.id, task_group_id=task_group_id)
    task_start = time.perf_counter()
    task_log.info("task_start", step="task_start")

    # --- submissions fetch ---
    t0 = time.perf_counter()
    filing = fetch_submissions(cik)
    task_log.info(
        "submissions_fetch",
        step="submissions_fetch",
        duration_ms=round((time.perf_counter() - t0) * 1000),
        extra={"accession_number": filing.accession_number},
    )

    # --- html download ---
    t0 = time.perf_counter()
    html_bytes = download_html(filing.source_url)
    task_log.info(
        "html_download",
        step="html_download",
        duration_ms=round((time.perf_counter() - t0) * 1000),
        extra={"bytes": len(html_bytes), "url": filing.source_url},
    )

    # --- pdf conversion ---
    t0 = time.perf_counter()
    pdf_path = convert_to_pdf(html_bytes, filing.source_url)
    task_log.info(
        "pdf_convert",
        step="pdf_convert",
        duration_ms=round((time.perf_counter() - t0) * 1000),
        extra={"pdf_path": str(pdf_path)},
    )

    # --- task complete ---
    task_log.info(
        "task_complete",
        step="task_complete",
        duration_ms=round((time.perf_counter() - task_start) * 1000),
    )
```

**Failure logging**:

```python
except Exception as exc:
    task_log.error(
        "task_failed",
        step="task_failed",
        error=f"{type(exc).__name__}: {exc}",
        duration_ms=round((time.perf_counter() - task_start) * 1000),
    )
    raise
```

---

### 13.4 Querying Logs with jq

```bash
# All failures
jq 'select(.level == "error")' logs/application-log.json

# Slowest PDF conversions (> 10s)
jq 'select(.step == "pdf_convert" and .duration_ms > 10000)' logs/application-log.json

# Full trace for a specific task group
jq 'select(.task_group_id == "3f7a1b2c-...")' logs/application-log.json

# Timeline for a specific ticker
jq 'select(.ticker == "AAPL") | {timestamp, step, duration_ms, error}' logs/application-log.json

# Bootstrap timing summary
jq 'select(.service == "bootstrap") | {step, duration_ms}' logs/application-log.json
```

---

## 14. Dependency Management (uv)

`uv` replaces `pip` + `virtualenv` + `pip-tools`. It resolves and installs dependencies ~10–100x faster and uses a single `pyproject.toml` as the source of truth.

### 14.1 Installation

```bash
# Install uv (macOS/Linux)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or via pip (if uv not yet available)
pip install uv
```

### 14.2 pyproject.toml

```toml
[project]
name = "sec-pipeline"
version = "1.2.0"
description = "Async SEC EDGAR 10-K ingestion pipeline"
requires-python = ">=3.11"

dependencies = [
    "fastapi>=0.111.0",
    "uvicorn[standard]>=0.29.0",
    "celery[redis]>=5.3.0",
    "redis>=5.0.0",
    "httpx>=0.27.0",
    "sqlalchemy>=2.0.0",
    "alembic>=1.13.0",
    "weasyprint>=61.0",
    "structlog>=24.0.0",
    "pydantic-settings>=2.0.0",
    "gradio>=4.0.0",
    "python-multipart>=0.0.9",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0.0",
    "pytest-asyncio>=0.23.0",
    "pytest-cov>=5.0.0",
    "respx>=0.21.0",
    "fakeredis>=2.23.0",
    "ruff>=0.4.0",
    "mypy>=1.10.0",
    "types-redis",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.uv]
dev-dependencies = [
    "pytest>=8.0.0",
    "pytest-asyncio>=0.23.0",
    "pytest-cov>=5.0.0",
    "respx>=0.21.0",
    "fakeredis>=2.23.0",
    "ruff>=0.4.0",
    "mypy>=1.10.0",
    "types-redis",
]
```

### 14.3 Commands

```bash
# Create venv and install all deps (first time)
uv sync

# Install including dev dependencies
uv sync --extra dev

# Add a new runtime dependency
uv add httpx

# Add a dev-only dependency
uv add --dev pytest-cov

# Run a command inside the venv without activating
uv run python -m app.main
uv run celery -A celery_app.app worker ...
uv run pytest tests/

# Upgrade all dependencies to latest compatible versions
uv sync --upgrade

# Export a requirements.txt (e.g. for Docker COPY)
uv export --no-hashes > requirements.txt
```

### 14.4 Lockfile

`uv` generates a `uv.lock` file — commit this to version control. It ensures every developer and CI run uses identical resolved versions.

```bash
# After pulling changes with an updated pyproject.toml
uv sync   # updates environment to match uv.lock

# Force re-resolve (e.g. after manually editing pyproject.toml)
uv lock
uv sync
```

---

## 15. Local Development Shell Scripts

All scripts live in `scripts/`. They are standalone — run any one independently to start just that service, or run `start_all.sh` to bring everything up in coordinated background processes.

**Prerequisite**: `uv sync --extra dev` must have been run once. Redis must be installed (`brew install redis` on macOS or `apt install redis-server` on Linux).

---

### `scripts/setup.sh` — First-time environment setup

```bash
#!/usr/bin/env bash
set -euo pipefail

echo "==> Installing uv (if not present)..."
if ! command -v uv &>/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.cargo/bin:$PATH"
fi

echo "==> Creating virtual environment and installing dependencies..."
uv sync --extra dev

echo "==> Copying .env template..."
if [ ! -f .env ]; then
  cp .env.example .env
  echo "    .env created — fill in ORG_NAME and CONTACT_EMAIL before starting."
fi

echo "==> Creating data directories..."
mkdir -p data/active data/archive data/db logs

echo "==> Done. Run ./scripts/init_db.sh next."
```

---

### `scripts/init_db.sh` — Initialise SQLite schema

```bash
#!/usr/bin/env bash
set -euo pipefail
source .env 2>/dev/null || true

echo "==> Initialising SQLite database at ${SQLITE_PATH:-data/db/sec_pipeline.db}..."
uv run python -c "
from app.db.sqlite import engine
from app.db.models import Base
from app.db.fts import create_fts_table
Base.metadata.create_all(engine)
create_fts_table(engine)
print('Schema created successfully.')
"
echo "==> Enabling WAL mode..."
uv run python -c "
from app.db.sqlite import engine
with engine.connect() as conn:
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
print('WAL mode enabled.')
"
echo "==> SQLite ready."
```

---

### `scripts/start_redis.sh` — Start Redis server

```bash
#!/usr/bin/env bash
set -euo pipefail

REDIS_PORT=${REDIS_PORT:-6379}
PID_FILE="/tmp/redis-sec-pipeline.pid"

if redis-cli -p "$REDIS_PORT" ping &>/dev/null; then
  echo "==> Redis already running on port $REDIS_PORT."
  exit 0
fi

echo "==> Starting Redis on port $REDIS_PORT..."
redis-server \
  --port "$REDIS_PORT" \
  --daemonize yes \
  --pidfile "$PID_FILE" \
  --logfile logs/redis.log \
  --loglevel notice

sleep 1
if redis-cli -p "$REDIS_PORT" ping | grep -q PONG; then
  echo "==> Redis started (PID: $(cat $PID_FILE))."
else
  echo "ERROR: Redis failed to start. Check logs/redis.log." >&2
  exit 1
fi
```

---

### `scripts/start_worker.sh` — Start Celery worker

```bash
#!/usr/bin/env bash
set -euo pipefail
source .env 2>/dev/null || true

LOG_FILE="logs/celery-worker.log"
mkdir -p logs

echo "==> Starting Celery worker (concurrency=10, queue=throttled_api)..."
uv run celery -A celery_app.app worker \
  --queues=throttled_api \
  --concurrency=10 \
  --worker-prefetch-multiplier=1 \
  --loglevel=info \
  --logfile="$LOG_FILE" \
  --detach \
  --pidfile="/tmp/celery-worker.pid"

sleep 2
if [ -f /tmp/celery-worker.pid ]; then
  echo "==> Celery worker started (PID: $(cat /tmp/celery-worker.pid))."
  echo "    Logs: $LOG_FILE"
else
  echo "ERROR: Celery worker failed to start. Check $LOG_FILE." >&2
  exit 1
fi
```

---

### `scripts/start_beat.sh` — Start Celery Beat scheduler

```bash
#!/usr/bin/env bash
set -euo pipefail
source .env 2>/dev/null || true

LOG_FILE="logs/celery-beat.log"
SCHEDULE_FILE="logs/celerybeat-schedule"
mkdir -p logs

echo "==> Starting Celery Beat scheduler..."
uv run celery -A celery_app.app beat \
  --loglevel=info \
  --logfile="$LOG_FILE" \
  --schedule="$SCHEDULE_FILE" \
  --detach \
  --pidfile="/tmp/celery-beat.pid"

sleep 1
if [ -f /tmp/celery-beat.pid ]; then
  echo "==> Celery Beat started (PID: $(cat /tmp/celery-beat.pid))."
  echo "    Logs: $LOG_FILE"
else
  echo "ERROR: Celery Beat failed to start. Check $LOG_FILE." >&2
  exit 1
fi
```

---

### `scripts/start_api.sh` — Start FastAPI server

```bash
#!/usr/bin/env bash
set -euo pipefail
source .env 2>/dev/null || true

HOST=${API_HOST:-0.0.0.0}
PORT=${API_PORT:-8000}
LOG_FILE="logs/api.log"
mkdir -p logs

echo "==> Starting FastAPI on $HOST:$PORT..."
uv run uvicorn app.main:app \
  --host "$HOST" \
  --port "$PORT" \
  --log-level info \
  > "$LOG_FILE" 2>&1 &

echo $! > /tmp/api.pid
sleep 2

if curl -sf "http://localhost:$PORT/health" &>/dev/null; then
  echo "==> API running at http://localhost:$PORT (PID: $(cat /tmp/api.pid))."
else
  echo "WARNING: API may still be starting. Check $LOG_FILE."
fi
```

---

### `scripts/start_all.sh` — Bring up the full local stack

```bash
#!/usr/bin/env bash
set -euo pipefail

echo "=============================="
echo "  SEC Pipeline — Start All"
echo "=============================="

./scripts/start_redis.sh
./scripts/start_api.sh
./scripts/start_worker.sh
./scripts/start_beat.sh

echo ""
echo "=============================="
echo "  All services running."
echo "  API:    http://localhost:${API_PORT:-8000}"
echo "  Docs:   http://localhost:${API_PORT:-8000}/docs"
echo "  Logs:   ./logs/"
echo "  Stop:   ./scripts/stop_all.sh"
echo "=============================="
```

---

### `scripts/stop_all.sh` — Stop all background services

```bash
#!/usr/bin/env bash
set -euo pipefail

echo "==> Stopping services..."

for pidfile in /tmp/api.pid /tmp/celery-worker.pid /tmp/celery-beat.pid; do
  if [ -f "$pidfile" ]; then
    PID=$(cat "$pidfile")
    if kill -0 "$PID" 2>/dev/null; then
      kill "$PID" && echo "    Stopped PID $PID ($pidfile)."
    fi
    rm -f "$pidfile"
  fi
done

REDIS_PID="/tmp/redis-sec-pipeline.pid"
if [ -f "$REDIS_PID" ]; then
  redis-cli -p "${REDIS_PORT:-6379}" shutdown nosave 2>/dev/null || true
  rm -f "$REDIS_PID"
  echo "    Redis stopped."
fi

echo "==> All services stopped."
```

---

### `scripts/run_tests.sh` — Run the full test suite

```bash
#!/usr/bin/env bash
set -euo pipefail

echo "==> Running linter (ruff)..."
uv run ruff check app/ celery_app/ tests/
uv run ruff format --check app/ celery_app/ tests/

echo "==> Running type checker (mypy)..."
uv run mypy app/ celery_app/ --ignore-missing-imports

echo "==> Running tests with coverage..."
uv run pytest tests/ \
  --cov=app \
  --cov=celery_app \
  --cov-report=term-missing \
  --cov-report=html:logs/coverage \
  --cov-fail-under=80 \
  -v

echo "==> All checks passed."
echo "    Coverage report: logs/coverage/index.html"
```

---

### `scripts/bootstrap_only.sh` — Force re-run SEC directory bootstrap

```bash
#!/usr/bin/env bash
set -euo pipefail
source .env 2>/dev/null || true

echo "==> Clearing bootstrap:done flag in Redis..."
uv run python -c "
import redis, os
r = redis.from_url(os.getenv('REDIS_URL', 'redis://localhost:6379/0'))
r.delete('bootstrap:done')
print('Flag cleared.')
"

echo "==> Running bootstrap..."
uv run python -m app.sec.bootstrap

echo "==> Bootstrap complete."
```

---

## 16. Code Quality (Ruff)

Ruff replaces `flake8`, `isort`, `pyupgrade`, `bandit` (partially), and `black` — one tool, one config, one fast pass.

### 16.1 Configuration (in `pyproject.toml`)

```toml
[tool.ruff]
target-version = "py311"
line-length = 100
src = ["app", "celery_app", "tests"]

[tool.ruff.lint]
select = [
    "E",    # pycodestyle errors
    "W",    # pycodestyle warnings
    "F",    # pyflakes (undefined names, unused imports)
    "I",    # isort (import order)
    "N",    # pep8-naming (class/function/variable naming conventions)
    "UP",   # pyupgrade (modernise syntax: f-strings, type hints, etc.)
    "B",    # flake8-bugbear (likely bugs and design issues)
    "C4",   # flake8-comprehensions (unnecessary list/dict/set calls)
    "SIM",  # flake8-simplify (simplifiable code patterns)
    "RUF",  # ruff-native rules
    "S",    # flake8-bandit (security: hardcoded passwords, subprocess, etc.)
    "T20",  # flake8-print (no stray print() calls in production code)
    "PTH",  # flake8-use-pathlib (use Path instead of os.path)
    "ERA",  # flake8-eradicate (commented-out dead code)
    "PL",   # pylint rules
    "TRY",  # flake8-try-except-raise (exception handling patterns)
]

ignore = [
    "S101",   # allow assert statements (needed in tests)
    "S104",   # allow binding to 0.0.0.0 (intentional for API)
    "TRY003", # allow long messages in raise statements
    "PLR0913",# allow functions with many arguments (tasks have several params)
    "B008",   # allow function calls in default args (FastAPI Depends pattern)
]

[tool.ruff.lint.per-file-ignores]
"tests/**" = [
    "S",      # all bandit rules off in tests (fixtures use hardcoded creds)
    "T20",    # allow print() in tests
    "ERA001", # allow commented-out test cases
]
"celery_app/tasks/**" = [
    "TRY300", # allow try/except/else pattern in tasks
]

[tool.ruff.lint.isort]
known-first-party = ["app", "celery_app"]
force-sort-within-sections = true

[tool.ruff.lint.pylint]
max-args = 8

[tool.ruff.format]
quote-style = "double"
indent-style = "space"
skip-magic-trailing-comma = false
line-ending = "auto"
```

---

### 16.2 Key Rules Explained

| Rule Set | What It Enforces | Why It Matters Here |
|---|---|---|
| `F` (pyflakes) | No undefined names, no unused imports | Catches stale imports after refactors |
| `I` (isort) | Consistent import grouping: stdlib → third-party → local | Keeps every file readable without manual sorting |
| `UP` (pyupgrade) | Use `X \| Y` union types, `f"{}"` strings, `pathlib` | Keeps code idiomatic for Python 3.11+ |
| `B` (bugbear) | No mutable default args, no `assert` in non-test code, no broad `except Exception` without re-raise | Catches silent failure patterns common in async pipelines |
| `S` (bandit) | No hardcoded passwords, no `subprocess.shell=True`, no `pickle` | Security baseline for a service that handles financial data |
| `T20` (print) | No `print()` in production code | Ensures all output goes through structlog |
| `PTH` (pathlib) | Use `Path(...)` not `os.path.join(...)` | Consistent with the `file_manager.py` path logic |
| `SIM` (simplify) | Collapse nested `if`, remove redundant `else` after `return` | Keeps task logic flat and readable |
| `TRY` (tryceratops) | Don't `raise Exception(...)` bare, don't swallow exceptions silently | Critical for retry logic correctness |
| `ERA` (eradicate) | No commented-out code in commits | Dead code in task files causes confusion during debugging |

---

### 16.3 Pre-commit Integration

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.4.9
    hooks:
      - id: ruff
        args: [--fix]          # auto-fix safe violations
      - id: ruff-format        # format like black
```

```bash
# Install pre-commit hooks
uv run pre-commit install
```

### 16.4 CI Usage

```bash
# In CI — fail on any violation (no auto-fix)
uv run ruff check app/ celery_app/
uv run ruff format --check app/ celery_app/
```

---

## 17. Configuration & Environment Variables

```env
# .env
# App
APP_ENV=production               # development | production
ORG_NAME=YourCompany
CONTACT_EMAIL=admin@yourcompany.com
API_HOST=0.0.0.0
API_PORT=8000

# Redis
REDIS_URL=redis://localhost:6379/0
REDIS_PORT=6379

# SQLite
SQLITE_PATH=/data/db/sec_pipeline.db

# Celery
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
CELERY_CONCURRENCY=10
CELERY_RATE_LIMIT=10/s

# Pipeline
SEC_BOOTSTRAP_URL=https://www.sec.gov/files/company_tickers.json
SEC_SUBMISSIONS_BASE=https://data.sec.gov/submissions
SEC_ARCHIVE_BASE=https://www.sec.gov/Archives/edgar/data
SEC_EDGAR_FEED_BASE=https://www.sec.gov/cgi-bin/browse-edgar
SEC_REQUEST_TIMEOUT_CONNECT=5
SEC_REQUEST_TIMEOUT_READ=30

# Storage
DATA_ACTIVE_ROOT=/data/active
DATA_ARCHIVE_ROOT=/data/archive

# Scheduler
DAILY_SYNC_HOUR=2
DAILY_SYNC_MINUTE=0

# Logging
LOG_DIR=logs                     # directory for application-log.json and service logs
LOG_LEVEL=INFO                   # DEBUG | INFO | WARNING | ERROR
LOG_JSON_INDENT=false            # true for human-readable dev mode, false for prod (compact JSON Lines)
```

---

## 18. Project Directory Structure

```
sec-pipeline/
├── app/
│   ├── main.py                   # FastAPI app, lifespan events
│   ├── api/
│   │   ├── routes_fetch.py       # POST /api/fetch
│   │   ├── routes_status.py      # GET /api/status/{id}
│   │   └── routes_files.py       # GET /api/files/{ticker}/latest
│   ├── core/
│   │   ├── config.py             # Pydantic Settings (reads .env)
│   │   └── logging.py            # structlog setup → logs/application-log.json
│   ├── db/
│   │   ├── sqlite.py             # SQLAlchemy engine, session factory, WAL pragma
│   │   ├── models.py             # ORM models (CompanyMetadata, FilingRecord, etc.)
│   │   ├── fts.py                # FTS5 virtual table setup + rebuild helper
│   │   └── migrations/           # Alembic migration files
│   ├── cache/
│   │   ├── redis_client.py       # Redis connection pool
│   │   └── company_cache.py      # CIK map read/write helpers
│   ├── sec/
│   │   ├── client.py             # httpx async client with User-Agent
│   │   ├── bootstrap.py          # FR-1: load company_tickers.json
│   │   ├── submissions.py        # FR-2: parse submissions JSON
│   │   └── archive.py            # FR-3: download document from archive
│   ├── pdf/
│   │   └── converter.py          # WeasyPrint HTML→PDF conversion
│   ├── storage/
│   │   └── file_manager.py       # active/archive path logic, shutil.move ops
│   └── gradio_ui.py              # Optional Gradio interface
├── celery_app/
│   ├── app.py                    # Celery app factory
│   ├── tasks/
│   │   ├── fetch_task.py         # fetch_10k_task (FR-3) — with step timing logs
│   │   ├── delta_task.py         # delta_check_task (FR-4)
│   │   └── sync_task.py          # run_daily_sync orchestrator
│   └── beat_schedule.py          # Celery Beat config
├── tests/
│   ├── conftest.py               # shared fixtures (fakeredis, tmp SQLite, respx mocks)
│   ├── unit/
│   │   ├── test_submissions.py
│   │   ├── test_pdf_converter.py
│   │   └── test_file_manager.py
│   └── integration/
│       ├── test_fetch_pipeline.py
│       └── test_delta_sync.py
├── scripts/
│   ├── setup.sh                  # first-time uv env + dir setup
│   ├── init_db.sh                # SQLite schema + FTS5 + WAL
│   ├── start_redis.sh            # start Redis daemon
│   ├── start_api.sh              # start FastAPI (background)
│   ├── start_worker.sh           # start Celery worker (background)
│   ├── start_beat.sh             # start Celery Beat (background)
│   ├── start_all.sh              # bring up full stack
│   ├── stop_all.sh               # stop all background services
│   ├── bootstrap_only.sh         # force re-run SEC directory load
│   └── run_tests.sh              # ruff + mypy + pytest + coverage
├── docker/
│   ├── Dockerfile.api
│   ├── Dockerfile.worker
│   └── docker-compose.yml
├── logs/                         # gitignored — runtime logs
│   ├── application-log.json      # structured JSON Lines (all services)
│   ├── celery-worker.log
│   ├── celery-beat.log
│   ├── api.log
│   └── redis.log
├── data/                         # gitignored — runtime data
│   ├── active/
│   ├── archive/
│   └── db/
├── pyproject.toml                # uv deps + ruff + mypy config (single source of truth)
├── uv.lock                       # committed lockfile
├── .pre-commit-config.yaml       # ruff pre-commit hooks
├── .env.example
└── README.md
```

---

## 19. Agentic Coding Hints

> This section provides implementation-level guidance specifically for AI coding agents working on this codebase.

### Bootstrap Task (FR-1)
- Use FastAPI's `@asynccontextmanager` lifespan pattern — not deprecated `@app.on_event`.
- Use `httpx.AsyncClient` for the bootstrap fetch, not `requests`.
- SQLite bulk upsert: use `INSERT OR REPLACE INTO company_metadata ...` with `executemany`.
- Redis pipeline: batch all `HSET` commands using `redis.pipeline()` to avoid N round-trips.
- Check `bootstrap:done` before re-running to make restarts idempotent.

### Celery Tasks
- All tasks must be `bind=True` (access `self` for retry logic).
- Never call `async` functions directly inside Celery tasks — Celery workers are synchronous by default. Use `asyncio.run()` or `anyio.run()` to bridge, or configure Celery with `gevent`/`eventlet`.
- Alternatively, use `celery[gevent]` and launch with `--pool=gevent` for true async I/O inside tasks.
- Use `self.update_state(state='PROGRESS', meta={...})` for fine-grained task progress if needed.

### Rate Limiting
- `rate_limit = "10/s"` in `task_annotations` applies **per worker**. With multiple worker hosts, the aggregate RPS will multiply. For single-host deployments this is correct. For multi-host, implement a Redis-based distributed counter with a 1-second TTL key.
- Example Redis counter approach:
  ```python
  def check_rate_limit(redis_client, limit=10):
      key = "rate_limit:sec_api"
      current = redis_client.incr(key)
      if current == 1:
          redis_client.expire(key, 1)
      if current > limit:
          raise RateLimitExceeded()
  ```

### PDF Conversion
- WeasyPrint requires system-level libraries: `libpango`, `libcairo`, `libgdk-pixbuf`. Include in Dockerfile.
- SEC HTML filings reference relative CSS/image paths. Before converting, rewrite relative URLs to absolute using `BeautifulSoup` or by setting WeasyPrint's `base_url` parameter to the archive URL.
- Example:
  ```python
  from weasyprint import HTML
  pdf_bytes = HTML(string=html_content, base_url=source_url).write_pdf()
  ```

### Archival Logic
- Always move files (not copy then delete) using `shutil.move()` to be atomic.
- Create archive directory before moving: `Path(archive_path).parent.mkdir(parents=True, exist_ok=True)`.
- Update SQLite in a transaction: update old record to `ARCHIVED`, insert new record as `ACTIVE` atomically. FTS5 triggers fire automatically on each UPDATE — no extra code needed.

### SQLite FTS5
- FTS5 is built into SQLite ≥ 3.9 (shipped with Python 3.x). No installation needed.
- The `content=` and `content_rowid=` options create a "content table" FTS index — it stores only pointers, not duplicate text. The INSERT/UPDATE/DELETE triggers keep it in sync.
- If the FTS index gets out of sync (e.g. after a crash mid-trigger), rebuild it with:
  ```python
  db.execute("INSERT INTO filing_search(filing_search) VALUES('rebuild')")
  ```
- Enable WAL mode on SQLite for concurrent reads during writes:
  ```python
  db.execute("PRAGMA journal_mode=WAL")
  db.execute("PRAGMA synchronous=NORMAL")
  ```

### Testing
- Mock `httpx` using `respx` library for unit tests — do not make real SEC API calls in tests.
- Use `pytest-asyncio` for async test functions.
- Use `fakeredis` for Redis in unit tests.
- For Celery tasks, use `task.apply()` (synchronous execution) in tests — do not require a running broker.

### Structured Logging
- Always call `configure_logging()` at the very top of `main.py` lifespan and at Celery worker startup (`worker_init` signal), before any other imports that might log.
- Use `log.bind(...)` to create child loggers with context attached — never pass `ticker=` and `task_id=` as keyword args on every log call; bind them once at task entry and reuse.
- Use `time.perf_counter()` (not `time.time()`) for duration measurements — it's monotonic and has nanosecond resolution.
- In `LOG_JSON_INDENT=true` (dev) mode, use `structlog.dev.ConsoleRenderer()` for stdout and `JSONRenderer()` for the file — lets you read pretty logs in terminal while file stays parseable.
- Never log raw HTTP response bodies — they can be megabytes (full 10-K HTML). Log `len(response.content)` instead.

### uv & pyproject.toml
- All scripts use `uv run <command>` — never activate the venv manually. `uv run` resolves the venv automatically from `pyproject.toml` in the current directory.
- Do not create a `requirements.txt` in the repo root. Only generate it when needed for Docker: `uv export --no-hashes > requirements.txt` as a build step.
- When adding a new dependency, run `uv add <package>` — do not hand-edit `pyproject.toml`. This keeps `uv.lock` in sync automatically.
- For Celery gevent pool: `uv add "celery[gevent]"` — the extras syntax works the same as pip.

### Shell Scripts
- All scripts must start with `set -euo pipefail` — `e` (exit on error), `u` (fail on unset variables), `o pipefail` (catch errors in pipes).
- Scripts should be idempotent: `start_redis.sh` checks if Redis is already running before starting; `init_db.sh` uses `CREATE TABLE IF NOT EXISTS`.
- Make scripts executable after creating them: `chmod +x scripts/*.sh`.
- `start_all.sh` sources each sub-script rather than calling them as subprocesses where possible — avoids subshell variable scoping issues.

### Ruff
- Run `uv run ruff check --fix app/` to auto-fix all safe violations before committing.
- The `ERA` (eradicate) rule will flag commented-out code — do not disable it. If code needs to stay commented for reference, move it to a `docs/` file instead.
- `S` (bandit) rules will flag `subprocess.run(shell=True)` — the shell scripts don't use Python subprocess, but if you ever shell out from Python code, always use `shell=False` with a list of args.
- `T20` will catch any `print()` left in task code — these should always be `log.debug(...)` calls instead.
- `PTH` will flag `os.path.join(...)` calls — use `Path(a) / b` pattern consistently throughout `file_manager.py`.

### Docker Compose Services
Define the following services (4 total, down from 6 with ES/Kibana removed):
- `api` — FastAPI server
- `worker` — Celery worker (`--queues=throttled_api --concurrency=10 --worker-prefetch-multiplier=1`)
- `beat` — Celery Beat scheduler
- `redis` — Redis 7

Mount two shared volumes between `api` and `worker`:
- `/data` — shared read/write access to active and archived PDFs
- `/data/db` — shared access to the SQLite file (single writer: `api` or `worker`, never both simultaneously — SQLite WAL mode handles concurrent reads safely)
- `/logs` — shared write access so all services append to the same `application-log.json`
