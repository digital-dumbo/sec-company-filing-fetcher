from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.dependencies import get_session, get_task_dispatcher
from app.api.schemas import FetchRequest, FetchResponse, FilingHistoryResponse, StatusResponse
from app.services.filing_api import FilingApiService, TaskDispatcher, UnknownTickersError

router = APIRouter()
log = structlog.get_logger()

SessionDep = Annotated[Session, Depends(get_session)]
DispatcherDep = Annotated[TaskDispatcher, Depends(get_task_dispatcher)]


def get_service(
    session: SessionDep,
    dispatcher: DispatcherDep,
) -> FilingApiService:
    return FilingApiService(session=session, dispatcher=dispatcher)


ServiceDep = Annotated[FilingApiService, Depends(get_service)]


@router.get("/health")
def health(service: ServiceDep) -> dict[str, object]:
    return service.health()


@router.post("/api/fetch", response_model=FetchResponse, status_code=status.HTTP_202_ACCEPTED)
def fetch_filings(
    request: FetchRequest,
    service: ServiceDep,
) -> FetchResponse:
    try:
        task_group_id = service.submit_fetch(request.tickers)
    except UnknownTickersError as exc:
        log.warning(
            "unknown_tickers_rejected",
            service="api",
            step="fetch_validation",
            extra={"tickers": exc.tickers},
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown tickers: {exc.tickers}. Ensure tickers exist in SEC directory.",
        ) from exc
    return FetchResponse(
        task_group_id=task_group_id,
        message=(
            f"Processing {len(request.tickers)} tickers. "
            "Poll /api/status/{task_group_id} for updates."
        ),
    )


@router.get("/api/status/{task_group_id}", response_model=StatusResponse)
def get_status(
    task_group_id: str,
    service: ServiceDep,
) -> StatusResponse:
    response = service.get_status(task_group_id)
    if response is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task group not found")
    return response


@router.get("/api/files/{ticker}/latest")
def get_latest_file(
    ticker: str,
    service: ServiceDep,
) -> FileResponse:
    result = service.get_latest_pdf_path(ticker)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active filing found")

    filing, path = result
    filename = f"{filing.ticker}_{filing.form_type}_{filing.filing_date}.pdf"
    return FileResponse(path, media_type="application/pdf", filename=filename)


@router.get("/api/files/{ticker}/history", response_model=FilingHistoryResponse)
def get_file_history(
    ticker: str,
    service: ServiceDep,
) -> FilingHistoryResponse:
    return service.get_history(ticker)


@router.get("/api/files/{ticker}/archive/{accession_number}")
def get_archived_file(ticker: str, accession_number: str) -> Response:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=(
            f"Archived file serving for {ticker.upper()} accession {accession_number} "
            "will be implemented with archival workflow."
        ),
    )
