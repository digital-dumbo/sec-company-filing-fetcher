# Repository Guidance

## ExecPlans

When writing complex features, multi-service changes, or significant refactors, use an ExecPlan from `.agent/PLANS.md` from design through implementation. The main product plan for this repository starts at `.agent/execplans/sec_edgar_pipeline_execplan.md`.

Keep ExecPlans as living documents. Update `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` whenever work advances or a decision changes.

## Project Conventions

This repository implements the SEC EDGAR asynchronous 10-K ingestion pipeline described in `docs/SEC_EDGAR_Pipeline_PRD.md`.

Use `uv` for dependency management and command execution. Prefer:

    uv sync
    uv run pytest
    uv run ruff check .
    uv run ruff format .

Application code lives in `app/`. Tests live in `tests/`. Local helper scripts live in `scripts/`.

Do not commit secrets. Runtime configuration belongs in `.env`, using `.env.example` as the template.
