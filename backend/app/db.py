"""SQLite engine and migrations (docs/SPEC.md "Data model").

Every connection gets WAL, ``foreign_keys=ON`` and a busy timeout. The schema
comes only from Alembic (``migrate``), never from ``create_all``.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlmodel import Session

BUSY_TIMEOUT_MS = 5_000
MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def _url(db_path: Path) -> str:
    return f"sqlite:///{Path(db_path).resolve()}"


def make_engine(db_path: Path) -> Engine:
    engine = create_engine(
        _url(db_path),
        connect_args={"timeout": BUSY_TIMEOUT_MS / 1000, "check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    return engine


def alembic_config(db_path: Path) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", _url(db_path))
    return cfg


def migrate(db_path: Path) -> None:
    """Bring ``db_path`` to the latest schema (creates the file if needed)."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(db_path), "head")


def session(engine: Engine) -> Session:
    return Session(engine, expire_on_commit=False)
