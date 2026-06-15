from urllib.parse import urlencode

COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_BASE_URL = "https://data.sec.gov/submissions"
SEC_ARCHIVE_BASE_URL = "https://www.sec.gov/Archives/edgar/data"
BROWSE_EDGAR_URL = "https://www.sec.gov/cgi-bin/browse-edgar"


def submissions_url(cik: str) -> str:
    return f"{SUBMISSIONS_BASE_URL}/CIK{cik.zfill(10)}.json"


def submissions_page_url(name: str) -> str:
    return f"{SUBMISSIONS_BASE_URL}/{name}"


def browse_edgar_delta_url(*, company_name: str, cik: str) -> str:
    query = urlencode(
        {
            "company": company_name,
            "CIK": cik,
            "type": "10-K",
            "owner": "only",
            "count": "1",
            "action": "getcurrent",
        }
    )
    return f"{BROWSE_EDGAR_URL}?{query}"


def archive_document_url(cik: str, accession_number: str, primary_document: str) -> str:
    cik_plain = str(int(cik))
    accession_clean = accession_number.replace("-", "")
    return f"{SEC_ARCHIVE_BASE_URL}/{cik_plain}/{accession_clean}/{primary_document}"
