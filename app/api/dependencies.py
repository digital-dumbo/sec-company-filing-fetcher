from collections.abc import Iterator

from sqlalchemy.orm import Session, sessionmaker

from app.db.schema import init_db
from app.db.session import get_engine, get_sessionmaker
from app.services.filing_api import FilingApiService, TaskDispatcher


def create_session_factory() -> sessionmaker[Session]:
    engine = get_engine()
    init_db(engine)
    return get_sessionmaker(engine)


def get_session() -> Iterator[Session]:
    session_factory = create_session_factory()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def get_task_dispatcher() -> TaskDispatcher:
    return TaskDispatcher()


def get_filing_api_service(
    session: Session,
    dispatcher: TaskDispatcher,
) -> FilingApiService:
    return FilingApiService(session=session, dispatcher=dispatcher)
