from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.config import settings


def make_engine():
    return create_engine(
        settings().database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=10000"},
    )


def session_for(request):
    with Session(request.app.state.engine) as session:
        yield session
