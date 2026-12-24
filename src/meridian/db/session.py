from collections.abc import Generator

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from meridian.identity.authentication import get_auth_engine


def get_runtime_engine() -> Engine:
    return get_auth_engine()


def get_db() -> Generator[Session, None, None]:
    with Session(get_runtime_engine()) as db:
        yield db
