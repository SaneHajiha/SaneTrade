"""Drain the bounded workspace queue using database leases."""

import argparse
from pathlib import Path
from time import sleep
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from services.api.db import connect
from services.api.settings import Settings
from services.api.workspace import _process


def step(engine: Engine, chart_root: Path | None = None) -> bool:
    with engine.connect() as conn:
        target = conn.execute(
            text("""
            SELECT j.id,r.owner_login FROM research_jobs j JOIN workspace_scoped_runs r ON r.id=j.id
            WHERE j.status='queued' OR (j.status='running' AND j.lease_until<=clock_timestamp())
            ORDER BY j.created_at,j.id LIMIT 1
        """)
        ).one_or_none()
    if target is None:
        return False
    key: UUID = target.id
    try:
        _process(engine, key, owner=target.owner_login, chart_root=chart_root)
    except HTTPException as error:
        if error.status_code != 409:
            raise
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    engine = connect(settings)
    if engine is None:
        raise SystemExit("Research database is unconfigured")
    try:
        while True:
            try:
                active = step(engine, settings.owner_research_chart_root)
            except SQLAlchemyError:
                if args.once:
                    raise SystemExit("Research database unavailable") from None
                sleep(5)
                continue
            if args.once:
                return
            sleep(0.25 if active else 2)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
