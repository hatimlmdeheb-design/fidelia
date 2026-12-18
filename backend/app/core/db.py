"""Database engine, sessions and the tenant (RLS) context.

Every transaction runs `set_config('app.tenant_id', ..., true)` and
`set_config('app.bypass_rls', ..., true)` so PostgreSQL Row-Level Security policies
enforce tenant isolation even if application code forgets a filter.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


engine = create_engine(
    settings.DATABASE_URL,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_pre_ping=True,
    pool_recycle=1800,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@dataclass(frozen=True)
class RLSContext:
    tenant_id: uuid.UUID | None = None
    bypass: bool = False


_SET_CTX = "select set_config('app.tenant_id', %s, true), set_config('app.bypass_rls', %s, true)"


def _apply(connection, ctx: RLSContext | None) -> None:
    tenant = str(ctx.tenant_id) if ctx and ctx.tenant_id else ""
    bypass = "on" if ctx and ctx.bypass else "off"
    connection.exec_driver_sql(_SET_CTX, (tenant, bypass))


@event.listens_for(Session, "after_begin")
def _after_begin(session: Session, transaction, connection) -> None:
    _apply(connection, session.info.get("rls"))


def set_rls(db: Session, tenant_id: uuid.UUID | None = None, bypass: bool = False) -> None:
    """Set the RLS context for this session. Applies immediately if a transaction is open."""
    ctx = RLSContext(tenant_id=tenant_id, bypass=bypass)
    db.info["rls"] = ctx
    if db.in_transaction():
        _apply(db.connection(), ctx)


def current_rls(db: Session) -> RLSContext:
    return db.info.get("rls") or RLSContext()


@contextmanager
def rls_scope(db: Session, tenant_id: uuid.UUID | None = None, bypass: bool = False) -> Iterator[None]:
    """Temporarily switch RLS context (e.g. public page resolving a business slug)."""
    previous = current_rls(db)
    set_rls(db, tenant_id, bypass)
    try:
        yield
        db.flush()  # pending writes made inside the scope must be sent under the scope's context
    finally:
        set_rls(db, previous.tenant_id, previous.bypass)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    # Endpoints commit explicitly; anything left uncommitted is rolled back.
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def db_healthcheck() -> bool:
    with engine.connect() as conn:
        return conn.execute(text("select 1")).scalar() == 1
