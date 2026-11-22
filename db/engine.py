import os
from pathlib import Path

from platformdirs import user_data_dir
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from db.models import Base


def get_db_path() -> Path:
    override = os.environ.get("EMON_DB_PATH")
    if override:
        return Path(override)
    folder = Path(user_data_dir("E-Monitoring", appauthor=False))
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "emonitoring.db"


def make_engine(path: Path | None = None):
    path = path or get_db_path()
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return engine


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)