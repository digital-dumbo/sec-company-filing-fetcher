# Harnessing Steps

Use this file as the operator guide for steering the repo step by step. The detailed living implementation plan is `.agent/execplans/sec_edgar_pipeline_execplan.md`; update that file as work proceeds.

## 0. Prepare The Local Environment

Install `uv` if it is not available:

    uv --version

Create local settings:

    cp .env.example .env

Edit `.env` and set:

    ORG_NAME=<your organization or project name>
    CONTACT_EMAIL=<your email>

Do this before any live SEC request. SEC can reject anonymous or vague user agents.

## 1. Dependency And Smoke Harness

Goal: prove the repo installs and the scaffold imports.

Run:

    uv sync
    uv run pytest
    uv run ruff check .

Expected result:

    2 passed

Steering prompt:

    Implement Milestone 1 from .agent/execplans/sec_edgar_pipeline_execplan.md. Keep the ExecPlan progress and decision log updated.

## 2. Configuration And Logging Harness

Goal: prove settings load from `.env`, path helpers match the PRD, and JSON logs are written.

Run:

    uv run pytest tests

Expected result: tests assert active/archive PDF paths and valid JSON Lines logging.

Steering prompt:

    Implement Milestone 2 from .agent/execplans/sec_edgar_pipeline_execplan.md. Add tests for settings, path helpers, and structured logging.

## 3. Database Harness

Goal: prove SQLite schema, indexes, and FTS5 search work in a temporary database.

Run:

    uv run pytest tests

Expected result: tests create tables, insert company and filing records, and search by company name through `filing_search`.

Steering prompt:

    Implement Milestone 3 from .agent/execplans/sec_edgar_pipeline_execplan.md. Use SQLAlchemy 2.0 models and SQLite FTS5 triggers.

## 4. SEC Parser Harness

Goal: prove SEC payloads can be parsed without making live network calls.

Run:

    uv run pytest tests

Expected result: mocked company ticker and submissions payloads produce padded CIKs, latest 10-K metadata, and correct archive URLs.

Steering prompt:

    Implement Milestone 4 from .agent/execplans/sec_edgar_pipeline_execplan.md. Use mocked HTTP tests first; do not call live SEC endpoints until configuration is valid.

## 5. API Harness

Goal: prove FastAPI endpoints work with fake queue and datastore boundaries.

Run:

    scripts/start_api.sh
    curl http://127.0.0.1:8000/health

Expected result:

    {"status":"ok",...}

Steering prompt:

    Implement Milestone 5 from .agent/execplans/sec_edgar_pipeline_execplan.md. Keep API tests independent from a live Celery worker.

## 6. Worker Harness

Goal: prove a background task can advance one ticker from request to active PDF using mocked SEC HTML.

Start Redis, then run:

    scripts/start_worker.sh

In another terminal:

    scripts/start_api.sh
    curl -X POST http://127.0.0.1:8000/api/fetch -H 'Content-Type: application/json' -d '{"tickers":["AAPL"]}'

Poll:

    curl http://127.0.0.1:8000/api/status/<task_group_id>

Expected result: status reaches `COMPLETED`, a PDF appears under `data/active/AAPL/10-K/`, and `logs/application-log.json` contains timed task steps.

Steering prompt:

    Implement Milestone 6 from .agent/execplans/sec_edgar_pipeline_execplan.md. Prove PDF creation, archival movement, Redis progress, and structured logs.

## 7. Daily Sync Harness

Goal: prove the scheduler dispatches delta checks and only ingests newer 10-K filings.

Run:

    scripts/start_beat.sh

Expected result: mocked tests show newer browse-edgar data dispatches a fetch task; older data does not.

Steering prompt:

    Implement Milestone 7 from .agent/execplans/sec_edgar_pipeline_execplan.md. Keep live SEC checks gated behind valid `.env` contact details.

## 8. UI Harness

Goal: prove the optional Gradio UI can submit tickers and show progress.

Run:

    scripts/start_api.sh
    scripts/start_worker.sh
    scripts/start_ui.sh

Expected result: the browser UI opens at `http://127.0.0.1:7862`, accepts comma-separated tickers, shows progress, and presents download links for completed filings.

Steering prompt:

    Implement Milestone 8 from .agent/execplans/sec_edgar_pipeline_execplan.md. Match the PRD interaction model without adding marketing or landing-page screens.

## Operating Rule

After every milestone, update `.agent/execplans/sec_edgar_pipeline_execplan.md` before moving on. The next contributor should be able to resume from that file alone.
