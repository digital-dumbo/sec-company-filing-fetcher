from fastapi import FastAPI

from app import __version__
from app.api.routes import router
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging(service="api")
    app = FastAPI(title="SEC EDGAR Filing Fetcher", version=__version__)
    app.include_router(router)

    return app


app = create_app()
