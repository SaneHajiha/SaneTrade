from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from services.api.settings import Settings


def connect(settings: Settings) -> Engine | None:
    url = settings.connection_url()
    if url is None:
        return None
    try:
        return create_engine(
            url, hide_parameters=True, pool_pre_ping=True, connect_args={"connect_timeout": 2}
        )
    except Exception:
        raise RuntimeError("Database configuration is invalid") from None
