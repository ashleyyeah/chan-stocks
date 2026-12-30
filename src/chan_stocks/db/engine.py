"""Engine / session factory creation for PostgreSQL (prod) and SQLite (local dev & tests)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def _sqlite_file_path(database_url: str) -> str | None:
    """Return the on-disk file path for a SQLite URL, or ``None`` for :memory:.

    Mirrors SQLAlchemy's URL semantics: ``sqlite:///foo.db`` is relative to the
    cwd while ``sqlite:////foo.db`` is absolute, so exactly one leading slash is
    stripped (two slashes mean an absolute path and are kept).
    """
    rest = re.sub(r"^sqlite(?:\+[a-z0-9_]+)?://", "", database_url)
    rest = rest.split("?", 1)[0].split("#", 1)[0]
    if rest.startswith("/") and not rest.startswith("//"):
        rest = rest[1:]
    if not rest or rest == ":memory:":
        return None
    return rest


def create_db_engine(database_url: str) -> Engine:
    """Create an ``Engine`` tuned for the given database URL.

    - SQLite: ensure the parent directory exists, enable ``PRAGMA foreign_keys=ON``
      (and WAL journal mode for file-backed DBs), and allow cross-thread use.
    - PostgreSQL: enable ``pool_pre_ping`` so stale connections are recycled.
    """
    engine_kwargs: dict[str, Any] = {}

    if database_url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"check_same_thread": False}
        file_path = _sqlite_file_path(database_url)
        is_file_backed = file_path is not None
        if is_file_backed and file_path:
            Path(file_path).parent.mkdir(parents=True, exist_ok=True)

        def _set_sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                if is_file_backed:
                    cursor.execute("PRAGMA journal_mode=WAL")
            finally:
                cursor.close()

        engine = create_engine(database_url, **engine_kwargs)
        event.listen(engine, "connect", _set_sqlite_pragmas)
        return engine

    if database_url.startswith("postgresql"):
        engine_kwargs["pool_pre_ping"] = True

    return create_engine(database_url, **engine_kwargs)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a ``sessionmaker`` bound to *engine*.

    ``expire_on_commit=False`` keeps returned ORM objects usable after their
    session commits/closes, which the repository layer relies on.
    """
    return sessionmaker(bind=engine, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Create all tables from the ORM metadata (convenience for dev & tests; Alembic owns prod)."""
    from chan_stocks.db.models import Base

    Base.metadata.create_all(engine)