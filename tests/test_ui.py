import httpx

from app.ui.gradio_app import (
    build_app,
    parse_ticker_input,
    poll_status,
    poll_status_history,
    submit_tickers,
    submit_tickers_to_history,
)


class FakeUiClient:
    base_url = "http://api.test"

    def __init__(self) -> None:
        self.submitted: list[list[str]] = []
        self.next_group_id = "group-1"

    def submit_fetch(self, tickers: list[str]) -> dict[str, str]:
        self.submitted.append(tickers)
        return {
            "task_group_id": self.next_group_id,
            "message": "Processing 2 tickers. Poll /api/status/{task_group_id} for updates.",
        }

    def get_status(self, task_group_id: str) -> dict[str, object]:
        return {
            "task_group_id": task_group_id,
            "status": "PROCESSING",
            "total": 2,
            "completed": 1,
            "failed": 0,
            "results": [
                {
                    "ticker": "AAPL",
                    "status": "ACTIVE",
                    "filing_date": "2024-11-01",
                    "pdf_download_url": "/api/files/AAPL/latest",
                    "error": None,
                },
                {
                    "ticker": "META",
                    "status": "CONVERTING",
                    "filing_date": None,
                    "pdf_download_url": None,
                    "error": None,
                },
            ],
        }


class ErrorUiClient(FakeUiClient):
    def submit_fetch(self, tickers: list[str]) -> dict[str, str]:
        request = httpx.Request("POST", "http://api.test/api/fetch")
        response = httpx.Response(
            422, json={"detail": "Unknown tickers: ['ZZZZ']"}, request=request
        )
        raise httpx.HTTPStatusError("bad request", request=request, response=response)


def test_parse_ticker_input_normalizes_and_deduplicates() -> None:
    assert parse_ticker_input(" aapl, META\nAAPL ,, googl ") == ["AAPL", "META", "GOOGL"]


def test_submit_tickers_posts_normalized_tickers() -> None:
    client = FakeUiClient()

    task_group_id, message, rows = submit_tickers("aapl, meta, AAPL", client)

    assert task_group_id == "group-1"
    assert message == "Processing 2 tickers. Poll /api/status/{task_group_id} for updates."
    assert rows == []
    assert client.submitted == [["AAPL", "META"]]


def test_submit_tickers_returns_validation_message_for_empty_input() -> None:
    task_group_id, message, rows = submit_tickers(" , \n ")

    assert task_group_id is None
    assert message == "Enter at least one ticker."
    assert rows == []


def test_submit_tickers_surfaces_api_errors() -> None:
    task_group_id, message, rows = submit_tickers("ZZZZ", ErrorUiClient())

    assert task_group_id is None
    assert message == "Unknown tickers: ['ZZZZ']"
    assert rows == []


def test_poll_status_formats_progress_and_download_urls() -> None:
    message, rows = poll_status("group-1", FakeUiClient())

    assert message == "PROCESSING: 1/2 finished (1 completed, 0 failed)"
    assert rows == [
        ["AAPL", "ACTIVE", "2024-11-01", "http://api.test/api/files/AAPL/latest", ""],
        ["META", "CONVERTING", "", "", ""],
    ]


def test_submit_tickers_to_history_appends_new_task_group() -> None:
    client = FakeUiClient()

    task_group_ids, error, message, rows = submit_tickers_to_history("aapl", ["old-group"], client)

    assert task_group_ids == ["old-group", "group-1"]
    assert error is None
    assert "old-grou PROCESSING: 1/2 finished (1 completed, 0 failed)" in message
    assert "group-1 PROCESSING: 1/2 finished (1 completed, 0 failed)" in message
    assert rows[0] == [
        "old-group",
        "AAPL",
        "ACTIVE",
        "2024-11-01",
        "http://api.test/api/files/AAPL/latest",
        "",
    ]


def test_submit_tickers_to_history_keeps_validation_error_visible() -> None:
    task_group_ids, error, message, rows = submit_tickers_to_history(
        "ZZZZ",
        ["group-1"],
        ErrorUiClient(),
    )

    assert task_group_ids == ["group-1"]
    assert error == "Unknown tickers: ['ZZZZ']"
    assert message.splitlines()[0] == "Unknown tickers: ['ZZZZ']"
    assert rows != []


def test_poll_status_history_returns_rows_for_all_task_groups() -> None:
    message, rows = poll_status_history(["group-1", "group-2"], FakeUiClient())

    assert "group-1 PROCESSING: 1/2 finished (1 completed, 0 failed)" in message
    assert "group-2 PROCESSING: 1/2 finished (1 completed, 0 failed)" in message
    assert [row[0] for row in rows] == ["group-1", "group-1", "group-2", "group-2"]


def test_poll_status_history_includes_submit_error() -> None:
    message, rows = poll_status_history(
        ["group-1"],
        FakeUiClient(),
        submit_error="Unknown tickers: ['ZZZZ']",
    )

    assert message.splitlines()[0] == "Unknown tickers: ['ZZZZ']"
    assert rows != []


def test_poll_status_without_task_group_is_noop() -> None:
    message, rows = poll_status(None, FakeUiClient())

    assert message == "No active task group."
    assert rows == []


def test_build_app_constructs_gradio_blocks() -> None:
    app = build_app(api_base_url="http://api.test")

    assert app is not None
