from collections.abc import Iterator
from contextlib import contextmanager
from threading import RLock

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base

_LOCK = RLock()
_ENGINES: dict[str, Engine] = {}
_SESSION_FACTORIES: dict[str, sessionmaker[Session]] = {}
_INITIALIZED_URLS: set[str] = set()


def _configure_sqlite_pragmas(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def get_engine(database_url: str) -> Engine:
    """Return a cached SQLAlchemy Engine for the given database URL."""
    with _LOCK:
        engine = _ENGINES.get(database_url)
        if engine is None:
            is_sqlite = database_url.startswith("sqlite")
            connect_args = {"check_same_thread": False} if is_sqlite else {}
            engine = create_engine(
                database_url,
                connect_args=connect_args,
                pool_pre_ping=True,
                future=True,
            )
            if is_sqlite:
                _configure_sqlite_pragmas(engine)
            _ENGINES[database_url] = engine
        return engine


def get_session_factory(database_url: str) -> sessionmaker[Session]:
    """Return a cached sessionmaker bound to the URL's engine."""
    with _LOCK:
        factory = _SESSION_FACTORIES.get(database_url)
        if factory is None:
            engine = get_engine(database_url)
            factory = sessionmaker(
                bind=engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
            _SESSION_FACTORIES[database_url] = factory
        return factory


def ensure_database_ready(database_url: str) -> None:
    """Create schema tables if missing (idempotent; Alembic manages versioned migrations)."""
    with _LOCK:
        if database_url in _INITIALIZED_URLS:
            return
    engine = get_engine(database_url)
    # Import ORM models so Base.metadata includes every table before create_all.
    import app.db.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with _LOCK:
        _INITIALIZED_URLS.add(database_url)


@contextmanager
def session_scope(database_url: str) -> Iterator[Session]:
    """Provide a transactional SQLAlchemy session with automatic commit/rollback."""
    ensure_database_ready(database_url)
    factory = get_session_factory(database_url)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
