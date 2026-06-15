from collections.abc import Mapping
from typing import Any

import httpx

from app.core.config import Settings, settings
from app.sec.parsers import (
    CompanyDirectoryEntry,
    FilingMetadata,
    find_latest_10k,
    normalize_cik,
    normalize_company_ticker_payload,
    parse_delta_feed,
)
from app.sec.urls import (
    COMPANY_TICKERS_URL,
    browse_edgar_delta_url,
    submissions_page_url,
    submissions_url,
)


class SECClient:
    def __init__(
        self,
        settings_: Settings | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings_ or settings
        self._client = http_client

    async def __aenter__(self) -> "SECClient":
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def fetch_company_directory(self) -> list[CompanyDirectoryEntry]:
        payload = await self.get_json(COMPANY_TICKERS_URL)
        return normalize_company_ticker_payload(payload)

    async def fetch_submissions(self, cik: str) -> dict[str, Any]:
        return await self.get_json(submissions_url(normalize_cik(cik)))

    async def find_latest_10k(self, cik: str) -> FilingMetadata | None:
        payload = await self.fetch_submissions(cik)
        filing = find_latest_10k(payload)
        if filing is not None:
            return filing

        for file_entry in payload.get("filings", {}).get("files", []):
            page_payload = await self.get_json(submissions_page_url(file_entry["name"]))
            filing = find_latest_10k(_merge_paged_submission_payload(payload, page_payload))
            if filing is not None:
                return filing
        return None

    async def download_html(self, url: str) -> bytes:
        response = await self.get(url)
        return response.content

    async def fetch_delta_feed(self, *, company_name: str, cik: str):
        response = await self.get(browse_edgar_delta_url(company_name=company_name, cik=cik))
        return parse_delta_feed(response.text)

    async def get_json(self, url: str) -> dict[str, Any]:
        response = await self.get(url)
        return response.json()

    async def get(self, url: str) -> httpx.Response:
        client = self._client or self._build_client()
        response = await client.get(url)
        response.raise_for_status()
        return response

    def _build_client(self) -> httpx.AsyncClient:
        self._client = httpx.AsyncClient(
            headers=self.settings.sec_headers,
            timeout=httpx.Timeout(connect=5.0, read=30.0, write=5.0, pool=5.0),
            follow_redirects=True,
        )
        return self._client


def _merge_paged_submission_payload(
    root_payload: Mapping[str, Any],
    page_payload: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "cik": root_payload["cik"],
        "name": root_payload.get("name"),
        "filings": {
            "recent": dict(page_payload),
            "files": [],
        },
    }
