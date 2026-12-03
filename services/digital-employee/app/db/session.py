from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Generator, Optional

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.db.models import Base

logger = logging.getLogger(__name__)


class DatabaseManager:
    """Manages isolated DB engines: agent_meta (oe_agent_app) and clinlims RO (oe_agent_ro)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.agent_engine: Engine = self._build_agent_engine(settings.database_url)
        self.clinlims_ro_engine: Optional[Engine] = (
            self._build_clinlims_ro_engine(settings.clinlims_ro_database_url)
            if settings.clinlims_ro_database_url
            else None
        )
        self._session_factory = sessionmaker(
            bind=self.agent_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    @staticmethod
    def _normalize_pg_url(url: str) -> str:
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        return url

    def _build_agent_engine(self, url: str) -> Engine:
        normalized = self._normalize_pg_url(url)
        if normalized.startswith("sqlite"):
            connect_args = {"check_same_thread": False}
            kwargs = {"connect_args": connect_args}
            if ":memory:" in normalized:
                kwargs["poolclass"] = StaticPool
            engine = create_engine(
                normalized,
                execution_options={"schema_translate_map": {"agent_meta": None}},
                **kwargs,
            )

            @event.listens_for(engine, "connect")
            def _enable_sqlite_fks(dbapi_conn, _connection_record):
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

            return engine

        return create_engine(
            normalized,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )

    def _build_clinlims_ro_engine(self, url: str) -> Engine:
        normalized = self._normalize_pg_url(url)
        if normalized.startswith("sqlite"):
            return create_engine(normalized, connect_args={"check_same_thread": False})
        return create_engine(
            normalized,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
        )

    def init_schema_if_sqlite(self) -> None:
        if self.agent_engine.dialect.name == "sqlite":
            with self.agent_engine.begin() as conn:
                Base.metadata.create_all(
                    bind=conn.execution_options(schema_translate_map={"agent_meta": None})
                )

    def create_session(self) -> Session:
        return self._session_factory()

    @contextmanager
    def session_scope(self) -> Generator[Session, None, None]:
        session = self.create_session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def check_health(self) -> bool:
        try:
            with self.agent_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception as exc:
            logger.warning("Agent DB healthcheck failed: %s", exc)
            return False

    def dispose(self) -> None:
        self.agent_engine.dispose()
        if self.clinlims_ro_engine is not None:
            self.clinlims_ro_engine.dispose()


_db_manager: Optional[DatabaseManager] = None


def init_db_manager(settings: Optional[Settings] = None) -> DatabaseManager:
    global _db_manager
    cfg = settings or get_settings()
    _db_manager = DatabaseManager(cfg)
    _db_manager.init_schema_if_sqlite()
    return _db_manager


def get_db_manager() -> DatabaseManager:
    global _db_manager
    if _db_manager is None:
        _db_manager = init_db_manager()
    return _db_manager


def get_db() -> Generator[Session, None, None]:
    db = get_db_manager().create_session()
    try:
        yield db
    finally:
        db.close()
