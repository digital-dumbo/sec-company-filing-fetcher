import os
from dataclasses import dataclass
from typing import Any

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")

import gradio as gr
import httpx

from app.core.config import settings

TERMINAL_STATUSES = {"COMPLETED", "PARTIAL_FAILURE", "FAILED"}


@dataclass(frozen=True)
class SubmitUiState:
    task_group_id: str | None
    message: str


class FilingApiClient:
    def __init__(self, base_url: str = settings.api_base_url) -> None:
        self.base_url = base_url.rstrip("/")

    def submit_fetch(self, tickers: list[str]) -> dict[str, Any]:
        response = httpx.post(
            f"{self.base_url}/api/fetch",
            json={"tickers": tickers},
            timeout=10.0,
        )
        response.raise_for_status()
        return response.json()

    def get_status(self, task_group_id: str) -> dict[str, Any]:
        response = httpx.get(f"{self.base_url}/api/status/{task_group_id}", timeout=10.0)
        response.raise_for_status()
        return response.json()


def parse_ticker_input(raw_tickers: str) -> list[str]:
    tickers = []
    for value in raw_tickers.replace("\n", ",").split(","):
        ticker = value.strip().upper()
        if ticker and ticker not in tickers:
            tickers.append(ticker)
    return tickers


def submit_tickers(
    raw_tickers: str, client: FilingApiClient | None = None
) -> tuple[str | None, str, list[list[str]]]:
    tickers = parse_ticker_input(raw_tickers)
    if not tickers:
        return None, "Enter at least one ticker.", []

    api_client = client or FilingApiClient()
    try:
        payload = api_client.submit_fetch(tickers)
    except httpx.HTTPStatusError as exc:
        detail = _response_detail(exc.response)
        return None, detail, []
    except httpx.HTTPError as exc:
        return None, f"API request failed: {exc}", []

    task_group_id = payload["task_group_id"]
    return task_group_id, payload["message"], []


def submit_tickers_to_history(
    raw_tickers: str,
    task_group_ids: list[str] | None,
    client: FilingApiClient | None = None,
) -> tuple[list[str], str | None, str, list[list[str]]]:
    task_group_id, message, _ = submit_tickers(raw_tickers, client)
    updated_task_group_ids = list(task_group_ids or [])
    if task_group_id:
        updated_task_group_ids.append(task_group_id)
        submit_error = None
    else:
        submit_error = message
    summary, rows = poll_status_history(updated_task_group_ids, client, submit_error=submit_error)
    return updated_task_group_ids, submit_error, summary, rows


def poll_status(
    task_group_id: str | None,
    client: FilingApiClient | None = None,
) -> tuple[str, list[list[str]]]:
    if not task_group_id:
        return "No active task group.", []

    api_client = client or FilingApiClient()
    try:
        payload = api_client.get_status(task_group_id)
    except httpx.HTTPStatusError as exc:
        return _response_detail(exc.response), []
    except httpx.HTTPError as exc:
        return f"API request failed: {exc}", []

    status = payload["status"]
    total = payload["total"]
    completed = payload["completed"]
    failed = payload["failed"]
    summary = (
        f"{status}: {completed + failed}/{total} finished ({completed} completed, {failed} failed)"
    )
    return summary, _status_rows(payload, api_client.base_url)


def poll_status_history(
    task_group_ids: list[str] | None,
    client: FilingApiClient | None = None,
    submit_error: str | None = None,
) -> tuple[str, list[list[str]]]:
    if not task_group_ids:
        return submit_error or "No submitted task groups.", []

    api_client = client or FilingApiClient()
    summaries = []
    if submit_error:
        summaries.append(submit_error)
    rows = []
    for task_group_id in task_group_ids:
        try:
            payload = api_client.get_status(task_group_id)
        except httpx.HTTPStatusError as exc:
            summaries.append(f"{task_group_id[:8]}: {_response_detail(exc.response)}")
            continue
        except httpx.HTTPError as exc:
            summaries.append(f"{task_group_id[:8]}: API request failed: {exc}")
            continue

        status = payload["status"]
        total = payload["total"]
        completed = payload["completed"]
        failed = payload["failed"]
        summaries.append(
            f"{task_group_id[:8]} {status}: {completed + failed}/{total} finished "
            f"({completed} completed, {failed} failed)"
        )
        rows.extend(_status_rows(payload, api_client.base_url, task_group_id=task_group_id))

    return "\n".join(summaries), rows


def _status_rows(
    payload: dict[str, Any],
    base_url: str,
    *,
    task_group_id: str | None = None,
) -> list[list[str]]:
    rows = []
    row_prefix = [task_group_id] if task_group_id is not None else []
    for result in payload.get("results", []):
        download_url = result.get("pdf_download_url") or ""
        rows.append(
            row_prefix
            + [
                result.get("ticker", ""),
                result.get("status", ""),
                result.get("filing_date") or "",
                f"{base_url}{download_url}" if download_url else "",
                result.get("error") or "",
            ]
        )
    return rows


def _response_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text
    return str(payload.get("detail", payload))


def build_app(api_base_url: str = settings.api_base_url) -> gr.Blocks:
    client = FilingApiClient(api_base_url)
    with gr.Blocks(title="SEC EDGAR Filing Fetcher") as app:
        task_group_ids = gr.State([])
        submit_error = gr.State(None)

        gr.Markdown("## SEC EDGAR 10-K Fetcher")
        with gr.Row():
            ticker_input = gr.Textbox(
                placeholder="AAPL, META, GOOGL",
                label="Company Tickers",
                scale=4,
            )
            submit_button = gr.Button("Submit", variant="primary", scale=1)

        status_text = gr.Textbox(label="Status", interactive=False)
        results_table = gr.Dataframe(
            headers=["Request ID", "Ticker", "Status", "Filing Date", "Download URL", "Error"],
            datatype=["str", "str", "str", "str", "str", "str"],
            row_count=0,
            column_count=6,
            interactive=False,
            label="Results",
        )
        refresh_button = gr.Button("Refresh")

        submit_button.click(
            fn=lambda raw, group_ids: submit_tickers_to_history(raw, group_ids, client),
            inputs=[ticker_input, task_group_ids],
            outputs=[task_group_ids, submit_error, status_text, results_table],
        )
        refresh_button.click(
            fn=lambda group_ids, error: poll_status_history(group_ids, client, error),
            inputs=[task_group_ids, submit_error],
            outputs=[status_text, results_table],
        )

        timer = gr.Timer(value=2.0, active=True)
        timer.tick(
            fn=lambda group_ids, error: poll_status_history(group_ids, client, error),
            inputs=[task_group_ids, submit_error],
            outputs=[status_text, results_table],
        )

    return app


def main() -> None:
    build_app().launch(server_name=settings.ui_host, server_port=settings.ui_port, quiet=True)


if __name__ == "__main__":
    main()
