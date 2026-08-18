"""
Database setup and session management for Praxis v0.3

Uses a single module-level engine/sessionmaker (created once) instead of a
new engine per call, and exposes get_db() as a generator dependency so
FastAPI closes the session at the end of every request. get_session() is
kept as a convenience for scripts/tests that need a standalone session
they close themselves.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from src.models import Base
from src.config import settings


_engine = None
_SessionLocal = None


def get_engine():
    """Return the singleton database engine, creating it on first call."""
    global _engine
    if _engine is None:
        _engine = create_engine(
            settings.DATABASE_URL,
            connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {}
        )
    return _engine


def get_session_factory():
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=get_engine())
    return _SessionLocal


def init_db(engine=None):
    """Initialize database tables"""
    if engine is None:
        engine = get_engine()
    Base.metadata.create_all(bind=engine)


def get_session() -> Session:
    """Get a standalone database session. Caller is responsible for closing it.
    Intended for scripts and tests, not for FastAPI route dependencies."""
    SessionLocal = get_session_factory()
    return SessionLocal()


def get_db():
    """FastAPI dependency: yields a session and guarantees it is closed
    after the request, even if the handler raises."""
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def seed_default_data(session: Session):
    """Seed database with default data (readiness models are created lazily
    by ReadinessEngine on first use, so there is nothing to pre-seed yet)."""
    session.commit()
