# Implement the SEC EDGAR Async 10-K Filing Pipeline

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. This plan follows `.agent/PLANS.md` and implements the product requirements copied into `docs/SEC_EDGAR_Pipeline_PRD.md`.

## Purpose / Big Picture

After this work, a user can submit a list of stock tickers, receive an immediate task group ID, poll for progress, and download the latest active 10-K PDF for each completed company. The system will keep a local SQLite audit trail, use Redis and Celery for non-blocking processing, respect SEC request limits, write structured JSON logs to `logs/application-log.json`, and maintain active and archived filing PDFs under `data/`.

The implementation is split into milestones so each step proves something visible: the project can install, configuration loads, the database initializes, SEC metadata can be parsed, API endpoints respond, Celery tasks advance state, PDFs are written, and the daily sync path can be exercised.

## Progress

- [x] (2026-06-14 15:45Z) Created repository steering scaffold: `AGENTS.md`, `.agent/PLANS.md`, copied PRD, and this initial ExecPlan.
- [x] (2026-06-14 15:45Z) Created project skeleton for FastAPI, Celery, SEC client, database, logging, services, UI, tests, data, logs, and scripts.
- [x] (2026-06-14 16:58Z) Implemented Milestone 1: project boot metadata, dependency lock, importable package smoke coverage, and FastAPI health smoke test.
- [x] (2026-06-14 17:09Z) Implemented Milestone 2: environment-driven settings, SEC header derivation, JSON Lines logging, deterministic filesystem path helpers, and unit tests.
- [x] (2026-06-14 17:30Z) Implemented Milestone 3: SQLAlchemy models, SQLite initialization, FTS5 triggers, session helpers, repository helpers, and database tests.
- [x] (2026-06-14 17:34Z) Implemented Milestone 4: SEC client, company directory normalization, latest 10-K discovery, paginated submissions fallback, archive URL helpers, and mocked tests.
- [x] (2026-06-14 17:45Z) Implemented Milestone 5: FastAPI schemas, route dependencies, health, fetch, status, latest PDF serving, history endpoint, API service boundary, and endpoint tests.
- [x] (2026-06-14 17:56Z) Implemented Milestone 6: Celery fetch task, Redis progress initialization/increments, worker orchestration service, PDF conversion boundary, archival behavior, cache-hit handling, failure progress, and worker tests.
- [x] (2026-06-14 19:16Z) Implemented Milestone 7: browse-edgar delta URL/parser, SEC delta client method, delta sync service, Celery Beat schedule, delta tasks, sync history updates, and mocked tests.
- [x] (2026-06-14 20:06Z) Implemented Milestone 8: Gradio operator UI, API client helpers, polling/results formatting, configurable UI host/port, UI tests, and harness documentation.

## Surprises & Discoveries

- Observation: The starting repository contained no files and no Git metadata.
  Evidence: `rg --files` returned no paths; `git status --short` returned `fatal: not a git repository`.
- Observation: The PRD is available outside the repository, so the scaffold copied it into `docs/SEC_EDGAR_Pipeline_PRD.md` to keep future implementation self-contained.
  Evidence: `wc -l` reported 1828 lines for the source PRD.
- Observation: Homebrew installed `uv 0.11.21`, and `uv sync` created `.venv` plus `uv.lock`.
  Evidence: `uv --version` returned `uv 0.11.21 (Homebrew 2026-06-11 x86_64-apple-darwin)`; `uv run pytest` collected and passed six tests.
- Observation: Running `uv` inside this managed workspace needs permission to access `/Users/manishhmundra/.cache/uv`.
  Evidence: sandboxed `uv run pytest` initially failed with `Operation not permitted` on the uv home cache; rerunning with scoped approval succeeded.
- Observation: FastAPI's `TestClient` currently emits an upstream Starlette deprecation warning in this environment.
  Evidence: `uv run pytest` passed with one warning from `.venv/lib/python3.12/site-packages/fastapi/testclient.py` about installing `httpx2`.
- Observation: `Settings(_env_file=...)` is sufficient for isolated configuration tests, so Milestone 2 does not need monkeypatching global environment variables.
  Evidence: `tests/test_core.py` writes a temporary `.env` and instantiates `Settings(_env_file=env_file)` to verify runtime values and SEC headers.
- Observation: The archive path helper needs an injectable timestamp to be testable without freezing global time.
  Evidence: `archive_pdf_path(..., archived_at=datetime(...))` produces the PRD archive filename deterministically in `tests/test_core.py`.
- Observation: SQLite trigger scripts cannot be initialized by naively splitting SQL on semicolons because trigger bodies contain semicolons.
  Evidence: The first database test run failed with `sqlite3.OperationalError: incomplete input`; switching `init_db` to SQLite's native `executescript` made all database tests pass.
- Observation: The local SQLite build includes FTS5, so no additional database extension package is needed.
  Evidence: `init_db` successfully creates `filing_search USING fts5`, and `tests/test_db.py` searches inserted filings by company name.
- Observation: The SEC boundary can be fully tested without live network access by using `respx` to mock `httpx.AsyncClient`.
  Evidence: `tests/test_sec.py` verifies required headers, directory fetch, recent submissions lookup, paginated fallback, and HTML download with mocked responses only.
- Observation: The root submissions payload contains the canonical CIK and company name, while paginated submission files contain only filing arrays.
  Evidence: `SECClient.find_latest_10k` merges paginated payloads with root `cik` and `name` before passing them to `find_latest_10k`.
- Observation: FastAPI 0.137 stores included routers as `_IncludedRouter` objects in `app.routes`, while request routing still works normally.
  Evidence: route introspection needed to inspect `route.original_router.routes`; endpoint tests using `TestClient` successfully call `/health`, `/api/fetch`, `/api/status/{task_group_id}`, and file endpoints.
- Observation: API tests do not need Redis or Celery if task dispatch is hidden behind a small `TaskDispatcher` boundary.
  Evidence: `tests/test_api.py` overrides `get_service` with a temp SQLite session and `RecordingDispatcher`, then verifies dispatch requests without starting external services.
- Observation: WeasyPrint imports require native libraries that are not installed in this local machine image.
  Evidence: importing `weasyprint.HTML` during test collection failed with missing `libgobject-2.0-0`; moving the import inside `WeasyPrintPdfConverter.convert` lets unit tests use fake converters without native PDF libraries.
- Observation: Redis progress keys need to be initialized when the API submits a task group, before workers increment completion or failure counts.
  Evidence: `TaskDispatcher.initialize_task_group` now initializes `task_group:{id}` through `RedisProgressStore`, and tests verify initialization separately from Celery dispatch.
- Observation: WeasyPrint native dependencies are now explicit and installed locally.
  Evidence: `Brewfile` tracks `glib`, `pango`, `cairo`, `gdk-pixbuf`, and `libffi`; `brew list --versions` reports `glib 2.88.1`, `pango 1.57.1`, `cairo 1.18.4`, `gdk-pixbuf 2.44.6_1`, and `libffi 3.5.2`; `scripts/check_native_deps.sh` renders a smoke PDF successfully.
- Observation: Delta-triggered fetches need a task group just like API-triggered fetches.
  Evidence: `DeltaSyncService.check_ticker` now creates a one-ticker `task_groups` row, initializes Redis progress through `TaskDispatcher.initialize_task_group`, and dispatches `fetch_10k_task` with that new `task_group_id`.
- Observation: The browse-edgar delta page can be parsed conservatively from accession-number and ISO-date patterns without committing to one SEC HTML table shape.
  Evidence: `parse_delta_feed` extracts `0000320193-24-000123` and `2024-11-01` from mocked HTML in `tests/test_delta.py`.
- Observation: Gradio UI construction and nonblocking local serving work, but this turn's long-running browser-verification server start was not approved.
  Evidence: `uv run python -c '... app.launch(... prevent_thread_lock=True) ... httpx.get(local_url) ...'` returned HTTP 200 and found the UI text; later approvals to start/stop a long-running server were rejected, so manual in-app browser verification was skipped.

## Decision Log

- Decision: Use the PRD's suggested `app/` package layout rather than a `src/` package layout.
  Rationale: The PRD examples name modules like `app/core/logging.py`, and matching those names reduces translation work for future agents.
  Date/Author: 2026-06-14 / Codex
- Decision: Put planning conventions under `.agent/` and repository guidance in `AGENTS.md`.
  Rationale: OpenAI's ExecPlan guidance uses an agent planning file plus `AGENTS.md`; this gives the user a short steering prompt and a durable implementation plan.
  Date/Author: 2026-06-14 / Codex
- Decision: Treat the first real implementation as local-first with SQLite, mocked SEC tests, and Redis/Celery integration behind scripts.
  Rationale: The pipeline has external services and SEC network constraints; local mocked proof points make each milestone testable before live SEC access.
  Date/Author: 2026-06-14 / Codex

## Outcomes & Retrospective

Milestone 1 is complete. The project now has a locked `uv` environment, package version metadata, a minimal FastAPI `/health` endpoint that returns `status`, `service`, and `version`, and smoke tests that prove the app package and planned module shells import without Redis, SQLite, or SEC network access.

Validation completed on 2026-06-14:

    uv run pytest
    6 passed, 1 warning

    uv run ruff check .
    All checks passed!

The remaining warning is external to this repository: FastAPI's `TestClient` imports Starlette's deprecated `httpx`-based client in the installed dependency set. It does not block Milestone 1, but it should be revisited if it becomes noisy in CI.

Milestone 2 is complete. Configuration now loads from `.env` or explicit env files through `Settings`, derives SEC-compliant request headers, and trims core string values. Logging can be configured for the default `logs/application-log.json` or a test-specific log directory; it writes one JSON object per line with timestamp, level, optional default service, step fields, and arbitrary extra context. Path helpers now match the PRD's active/archive PDF layout and accept test overrides for data root and archive timestamp.

Validation completed on 2026-06-14:

    uv run pytest
    9 passed, 1 warning

    uv run ruff check .
    All checks passed!

Milestone 3 is complete. The database layer now defines SQLAlchemy 2.0 models for `company_metadata`, `filing_records`, `task_groups`, and `sync_history`; initializes the SQLite tables, indexes, FTS5 virtual table, and filing triggers; exposes engine/session helpers with transactional rollback; and includes repository helpers for company upsert, task group creation, active filing lookup, filing insertion, and metadata search.

Validation completed on 2026-06-14:

    uv run pytest
    13 passed, 1 warning

    uv run ruff check .
    All checks passed!

Milestone 4 is complete. The SEC layer now has typed parser outputs for company directory entries and filing metadata, URL helpers for company tickers, submissions, paginated submissions, and archive documents, and an async `SECClient` that sends PRD-required SEC headers on every request. Latest 10-K discovery first checks `filings.recent`, then follows `filings.files[]` paginated submissions until it finds a 10-K or exhausts the list. Tests use mocked HTTP responses only; no live SEC requests are made.

Validation completed on 2026-06-14:

    uv run pytest
    20 passed, 1 warning

    uv run ruff check .
    All checks passed!

Milestone 5 is complete. The API now exposes `/health`, `POST /api/fetch`, `GET /api/status/{task_group_id}`, `GET /api/files/{ticker}/latest`, and `GET /api/files/{ticker}/history`. The route layer uses Pydantic request/response schemas and a `FilingApiService` boundary. The default dispatcher is a no-op placeholder for API-only development; Milestone 6 will wire it to Celery and Redis progress. SQLite-backed status and file serving are test-covered with temporary databases and files.

Validation completed on 2026-06-14:

    uv run pytest
    28 passed, 1 warning

    uv run ruff check .
    All checks passed!

Milestone 6 is complete. The default API dispatcher now initializes Redis task-group progress and enqueues `fetch_10k_task` on the `throttled_api` queue. The Celery task configures worker logging, initializes SQLite, and runs `Fetch10KPipeline`. The pipeline discovers the latest 10-K, handles cache hits, downloads HTML, converts to PDF through a converter boundary, archives previous active filings, updates SQLite/Redis progress, and marks failures. Tests cover fresh ingest with archival, cache-hit skip, failed lookup progress, and Celery dispatch arguments without requiring live SEC, Redis, or WeasyPrint native libraries.

Validation completed on 2026-06-14:

    uv run pytest
    32 passed, 1 warning

    uv run ruff check .
    All checks passed!

Native PDF dependency follow-up completed on 2026-06-14. Added `Brewfile`, `scripts/check_native_deps.sh`, and README instructions. Installed the Homebrew packages needed for WeasyPrint's native rendering path and updated `scripts/check.sh` so future local checks include a real WeasyPrint smoke render.

Validation completed on 2026-06-14:

    scripts/check.sh
    32 passed, 1 warning
    WeasyPrint native dependency check passed

Milestone 7 is complete. Celery Beat now schedules `app.tasks.delta.run_daily_sync` at the configured UTC hour/minute. The delta service loads active filings, records `sync_history`, checks browse-edgar for each active ticker, creates a one-ticker task group for newer filings, initializes progress state, and dispatches a fetch task. `delta_check_task` is also available for direct per-ticker checks. Tests cover URL generation, feed parsing, SEC client delta fetch, newer-filing dispatch, older-filing no-op behavior, and sync history updates.

Validation completed on 2026-06-14:

    scripts/check.sh
    39 passed, 1 warning
    WeasyPrint native dependency check passed

Milestone 8 is complete. The optional Gradio UI now provides a usable operator screen for submitting comma-separated tickers, receiving a task group ID/message, refreshing or auto-polling status, and displaying ticker/status/filing-date/download/error rows. UI configuration is controlled by `API_BASE_URL`, `UI_HOST`, and `UI_PORT`; the default UI URL is `http://127.0.0.1:7862`. Tests cover ticker parsing, submit success/error behavior, polling output, download URL formatting, and Gradio app construction.

Validation completed on 2026-06-14:

    .venv/bin/pytest
    46 passed, 1 warning

    .venv/bin/ruff check .
    All checks passed!

    scripts/check_native_deps.sh
    WeasyPrint native dependency check passed

## Context and Orientation

This repository starts as a new Python service for an asynchronous SEC EDGAR filing pipeline. SEC EDGAR is the United States Securities and Exchange Commission filing archive. A 10-K is an annual report filed by public companies. A CIK is a SEC company identifier; the PRD requires storing it as a 10-digit string such as `0000320193`.

The relevant files and directories are:

- `docs/SEC_EDGAR_Pipeline_PRD.md`: the product requirements and architecture.
- `pyproject.toml`: Python project metadata, dependencies, Ruff configuration, and pytest configuration.
- `app/api/`: FastAPI application and HTTP route modules.
- `app/core/`: settings, logging, and common runtime helpers.
- `app/db/`: SQLAlchemy engine, models, schema initialization, and query helpers.
- `app/sec/`: SEC HTTP client and parsers for company tickers, submissions, archive URLs, and delta checks.
- `app/tasks/`: Celery application and task definitions.
- `app/services/`: orchestration logic shared by API routes and workers.
- `app/ui/`: optional Gradio interface.
- `scripts/`: local harness commands for starting API, worker, beat, UI, linting, tests, and database setup.
- `tests/`: unit and integration tests.
- `data/active/` and `data/archive/`: local PDF storage roots.
- `logs/application-log.json`: structured JSON Lines log output.

Redis is a local service used both as the Celery broker and as a short-lived progress store. SQLite is the durable local database. Celery is the background task runner. Celery Beat is the scheduler that triggers the daily delta sync.

## Plan of Work

Milestone 1 makes the project installable. Fill in package `__init__.py` files, ensure `uv sync` creates the environment, add a minimal health route that imports, and add smoke tests that run without Redis or SEC network access.

Milestone 2 implements runtime configuration and logs. In `app/core/config.py`, use Pydantic settings to read environment variables from `.env`. In `app/core/logging.py`, configure `structlog` JSON Lines output to `logs/application-log.json`. In `app/core/paths.py`, centralize active and archive PDF path derivation.

Milestone 3 builds the database. In `app/db/models.py`, define SQLAlchemy 2.0 models for `company_metadata`, `filing_records`, `task_groups`, and `sync_history`. In `app/db/schema.py`, create tables and FTS5 triggers. Add tests that initialize a temporary SQLite file, insert a company and filing, and prove the FTS table returns a company name search.

Milestone 4 builds the SEC client using `httpx`. It must always send `User-Agent: <ORG_NAME> <CONTACT_EMAIL>` and `Accept-Encoding: gzip, deflate`. Implement parsers for `company_tickers.json`, submissions JSON pagination, latest 10-K extraction, and archive document URL construction. Unit tests should use mocked HTTP responses, not live SEC calls.

Milestone 5 builds FastAPI. Add `/health`, `POST /api/fetch`, `GET /api/status/{task_group_id}`, `GET /api/files/{ticker}/latest`, and `GET /api/files/{ticker}/history`. The first implementation can enqueue through a service boundary that tests can fake; do not require a live Celery worker for API unit tests.

Milestone 6 builds worker execution. Configure Celery with a `throttled_api` queue, `task_annotations={"app.tasks.*": {"rate_limit": "10/s"}}`, `worker_prefetch_multiplier=1`, and Redis broker settings. Implement `fetch_10k_task` so it updates SQLite and Redis progress, downloads HTML, converts to PDF with WeasyPrint, archives any previous active PDF, and logs timed steps.

Milestone 7 adds the daily delta sync. Add `run_daily_sync` and `delta_check_task`, schedule the run at 02:00 UTC by default, and allow the time to be configured by environment variables. Use mocked parser tests for browse-edgar responses before live SEC checks.

Milestone 8 adds the optional Gradio UI and end-to-end harness. The UI should let a user enter comma-separated tickers, submit to the API, poll progress, and show download links. Add scripts that start API, worker, beat, and UI as separate processes.

## Concrete Steps

From repository root `/Users/manishhmundra/dev/company/sec-company-filing-fetcher`, initialize dependencies:

    uv sync

Copy the environment template and edit contact details before any live SEC request:

    cp .env.example .env

The required fields are:

    ORG_NAME=YourOrgName
    CONTACT_EMAIL=you@example.com

Run the local checks after each milestone:

    uv run ruff format .
    uv run ruff check .
    uv run pytest

Start the API during API milestones:

    scripts/start_api.sh

Expected health check once Milestone 5 is implemented:

    curl http://127.0.0.1:8000/health
    {"status":"ok","redis":"connected","sqlite":"connected","company_count":...,"bootstrap_complete":true}

Start Redis before worker milestones. If Redis is available locally:

    redis-server

Start the worker and scheduler in separate terminals:

    scripts/start_worker.sh
    scripts/start_beat.sh

Submit a local ingestion request after Milestone 6:

    curl -X POST http://127.0.0.1:8000/api/fetch -H 'Content-Type: application/json' -d '{"tickers":["AAPL"]}'

Expected response:

    {"task_group_id":"<uuid>","message":"Processing 1 tickers. Poll /api/status/{task_group_id} for updates."}

Poll status:

    curl http://127.0.0.1:8000/api/status/<uuid>

Success means the status eventually becomes `COMPLETED`, the result for `AAPL` becomes `ACTIVE`, a PDF appears under `data/active/AAPL/10-K/`, and `logs/application-log.json` contains `task_start`, `submissions_fetch`, `html_download`, `pdf_convert`, and `task_complete` entries.

## Validation and Acceptance

Milestone 1 is accepted when `uv run pytest` passes and importing `app` succeeds.

Milestone 2 is accepted when changing `.env` values changes `settings`, path helper tests prove the PRD file naming convention, and a test log event writes valid JSON to `logs/application-log.json` or a temporary log file.

Milestone 3 is accepted when a temporary SQLite database creates all tables, the FTS5 triggers exist, inserting or updating a filing changes `filing_search`, and indexed ticker/date queries return expected rows.

Milestone 4 is accepted when mocked SEC responses prove ticker normalization, CIK padding, latest 10-K extraction, pagination fallback, and archive URL construction. No live SEC network access is required for unit tests.

Milestone 5 is accepted when API tests prove unknown tickers return HTTP 422, valid batch submissions return HTTP 202 quickly, status fallback works from SQLite when Redis data is missing, missing file downloads return 404, and existing active PDFs stream with `application/pdf`.

Milestone 6 is accepted when an integration test with mocked SEC HTML and a temporary data directory creates an active PDF, archives a previous active PDF, updates task group counts, and records structured log events with `duration_ms` for timed steps.

Milestone 7 is accepted when a mocked newer browse-edgar result dispatches a fetch task and an older result does not.

Milestone 8 is accepted when the UI can submit a ticker, show progress, and render a completed result with a download link against a running local API.

## Idempotence and Recovery

The scripts should be safe to run repeatedly. Database initialization must create missing tables and triggers without deleting existing records. Bootstrap must skip repeated SEC directory loads when Redis `bootstrap:done` is present and SQLite contains company rows, but it must be possible to force refresh with a later explicit command.

If `uv sync` fails because `uv` is missing, install `uv` first and rerun. If Redis is unavailable, API endpoints that depend on Redis should return a clear 503 and tests should use fakes where possible. If WeasyPrint system dependencies are missing, record the failure in `Surprises & Discoveries`, add install notes to `README.md`, and keep parser/database/API tests passing.

Live SEC requests must not run until `ORG_NAME` and `CONTACT_EMAIL` are set to real values. If SEC returns 403, treat it as a configuration problem and do not retry indefinitely.

## Artifacts and Notes

Important PRD requirements embedded in this plan:

- SEC requests must include a descriptive `User-Agent` and `Accept-Encoding: gzip, deflate`.
- SEC outbound requests must stay at or below 10 requests per second.
- `POST /api/fetch` must acknowledge batch requests in under 500 ms under normal local conditions.
- SQLite is the durable store and must include FTS5 for company and filing metadata search.
- Redis stores the CIK map, live progress, and Celery broker state.
- Logs are JSON Lines in `logs/application-log.json` and include per-step timing for I/O and PDF conversion.
- Active PDFs live under `data/active/{ticker}/10-K/{year}/`; old active PDFs move to `data/archive/{ticker}/10-K/{year}/`.

## Interfaces and Dependencies

Python version is `>=3.11,<3.13`.

Primary dependencies:

- FastAPI and Uvicorn for HTTP endpoints.
- Celery and Redis for background tasks and progress state.
- SQLAlchemy and SQLite for durable state.
- httpx for SEC HTTP calls.
- WeasyPrint for HTML-to-PDF conversion.
- structlog for JSON logging.
- Pydantic Settings for environment configuration.
- Gradio for the optional UI.
- pytest, respx, freezegun, and Ruff for tests and code quality.

Stable module interfaces to implement:

- `app.core.config.settings`
- `app.core.logging.configure_logging(service: str | None = None) -> None`
- `app.core.paths.active_pdf_path(ticker: str, form_type: str, filing_date: str) -> pathlib.Path`
- `app.core.paths.archive_pdf_path(ticker: str, form_type: str, filing_date: str) -> pathlib.Path`
- `app.db.session.get_engine()`
- `app.db.schema.init_db()`
- `app.sec.client.SECClient`
- `app.sec.parsers.normalize_company_ticker_payload(payload: dict) -> list[CompanyDirectoryEntry]`
- `app.sec.parsers.find_latest_10k(submissions_payload: dict) -> FilingMetadata | None`
- `app.sec.urls.archive_document_url(cik: str, accession_number: str, primary_document: str) -> str`
- `app.api.main.create_app() -> fastapi.FastAPI`
- `app.tasks.celery_app.celery_app`
- `app.tasks.fetch.fetch_10k_task`
- `app.tasks.delta.run_daily_sync`
- `app.tasks.delta.delta_check_task`

## Change Notes

2026-06-14 / Codex: Created the initial scaffold and ExecPlan from the PRD and OpenAI ExecPlan guidance so future work can proceed one milestone at a time.
