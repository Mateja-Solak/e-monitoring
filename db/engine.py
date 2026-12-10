import os
from pathlib import Path

from platformdirs import user_data_dir
from sqlalchemy import create_engine, event, inspect, text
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
    _add_missing_columns(engine)
    return engine


def _add_missing_columns(engine):
    """Dodaje kolone koje su naknadno dodane u modele a create_all ih ne
    dodaje u postojeće tablice (create_all samo kreira tablice koje ne postoje)."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            existing_columns = {col["name"] for col in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing_columns:
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                conn.execute(
                    text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}')
                )


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)