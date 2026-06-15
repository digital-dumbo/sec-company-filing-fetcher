import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.sec.urls import archive_document_url


@dataclass(frozen=True)
class CompanyDirectoryEntry:
    cik: str
    ticker: str
    company_name: str


@dataclass(frozen=True)
class FilingMetadata:
    cik: str
    company_name: str | None
    accession_number: str
    filing_date: date
    form_type: str
    primary_document: str
    source_url: str


@dataclass(frozen=True)
class DeltaFilingMetadata:
    accession_number: str
    filing_date: date


def normalize_cik(cik: int | str) -> str:
    return str(cik).strip().zfill(10)


def normalize_company_ticker_payload(payload: dict[str, Any]) -> list[CompanyDirectoryEntry]:
    entries = []
    for raw_entry in payload.values():
        entries.append(
            CompanyDirectoryEntry(
                cik=normalize_cik(raw_entry["cik_str"]),
                ticker=str(raw_entry["ticker"]).strip().upper(),
                company_name=str(raw_entry["title"]).strip(),
            )
        )
    return sorted(entries, key=lambda entry: entry.ticker)


def find_latest_10k(submissions_payload: dict[str, Any]) -> FilingMetadata | None:
    recent = submissions_payload.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    for index, form_type in enumerate(forms):
        if form_type == "10-K":
            return _filing_metadata_from_recent(submissions_payload, recent, index)
    return None


def parse_delta_feed(html: str) -> DeltaFilingMetadata | None:
    accession_match = re.search(r"\b\d{10}-\d{2}-\d{6}\b", html)
    date_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", html)
    if accession_match is None or date_match is None:
        return None
    return DeltaFilingMetadata(
        accession_number=accession_match.group(0),
        filing_date=date.fromisoformat(date_match.group(0)),
    )


def _filing_metadata_from_recent(
    submissions_payload: dict[str, Any],
    recent: dict[str, list[str]],
    index: int,
) -> FilingMetadata:
    cik = normalize_cik(submissions_payload["cik"])
    accession_number = recent["accessionNumber"][index]
    primary_document = recent["primaryDocument"][index]
    form_type = recent["form"][index]
    return FilingMetadata(
        cik=cik,
        company_name=submissions_payload.get("name"),
        accession_number=accession_number,
        filing_date=date.fromisoformat(recent["filingDate"][index]),
        form_type=form_type,
        primary_document=primary_document,
        source_url=archive_document_url(cik, accession_number, primary_document),
    )
