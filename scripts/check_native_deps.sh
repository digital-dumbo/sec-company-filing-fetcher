#!/usr/bin/env bash
set -euo pipefail

uv run python -c 'from pathlib import Path; from tempfile import TemporaryDirectory; from weasyprint import HTML; tmp = TemporaryDirectory(); path = Path(tmp.name) / "weasyprint-smoke.pdf"; HTML(string="<h1>SEC EDGAR Pipeline</h1>").write_pdf(path); assert path.exists() and path.stat().st_size > 0; print(f"WeasyPrint native dependency check passed: {path}")'
