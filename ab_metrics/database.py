import os
from datetime import UTC, datetime

from sqlalchemy import Connection, Engine, Table, create_engine, event
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ab_metrics.schema import metadata


def make_engine(url: str | None = None) -> Engine:
    database_url = url or os.getenv("DATABASE_URL", "sqlite:///ab_metrics.sqlite3")
    engine = create_engine(database_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys = ON")

    return engine


def conflict_insert(connection: Connection, table: Table):
    if connection.dialect.name == "sqlite":
        return sqlite_insert(table)
    return postgresql_insert(table)


def as_utc(timestamp: datetime) -> datetime:
    # SQLite returns timestamps without a time zone. All values are stored in UTC.
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)


if __name__ == "__main__":
    metadata.create_all(make_engine())
