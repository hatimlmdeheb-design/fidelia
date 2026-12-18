"""Authentication: login, server-side sessions, password reset and invitations."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import ratelimit
from app.core.config import settings
from app.core.db import rls_scope
from app.core.errors import AppError, Unauthorized
from app.core.security import (
    hash_password,
    needs_rehash,
    new_token,
    password_problems,
    sha256_hex,
    verify_password,
)
from app.models import AuthSession, Employee, EmployeeStatus, Tenant, TenantStatus, User, UserToken
from app.services.audit import Actor, audit

LOCKOUT_THRESHOLD = 8
LOCKOUT_MINUTES = 15


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class NewSession:
    token: str
    csrf: str
    session: AuthSession


def memberships(db: Session, user_id: uuid.UUID) -> list[Employee]:
    """Active memberships across tenants (needs bypass: user may belong to several tenants)."""
    with rls_scope(db, bypass=True):
        rows = db.scalars(
            select(Employee)
            .join(Tenant, Tenant.id == Employee.tenant_id)
            .where(
                Employee.user_id == user_id,
                Employee.status == EmployeeStatus.active,
                Tenant.status.in_([TenantStatus.active, TenantStatus.pending]),
            )
        ).all()
    return list(rows)


def authenticate(db: Session, email: str, password: str, ip: str | None) -> User:
    email = email.strip().lower()
    ratelimit.hit(f"login:{ip}:{email}", settings.RATE_LIMIT_LOGIN)
    user = db.scalar(select(User).where(User.email == email))
    if user and user.locked_until and user.locked_until > now():
        raise AppError("Cuenta bloqueada temporalmente por intentos fallidos. Inténtalo más tarde.", "locked", 423)
    if not verify_password(password, user.password_hash if user else None) or not user or not user.is_active:
        if user:
            user.failed_logins += 1
            if user.failed_logins >= LOCKOUT_THRESHOLD:
                user.locked_until = now() + timedelta(minutes=LOCKOUT_MINUTES)
                user.failed_logins = 0
            with rls_scope(db, bypass=True):
                audit(db, "auth.login_failed", Actor(user_id=user.id, ip=ip), entity_type="user", entity_id=user.id)
            db.commit()
        raise Unauthorized("Email o contraseña incorrectos", "invalid_credentials")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now()
    ratelimit.reset(f"login:{ip}:{email}", settings.RATE_LIMIT_LOGIN)
    return user


def create_session(db: Session, user: User, ip: str | None, user_agent: str | None) -> NewSession:
    token, csrf = new_token(32), new_token(24)
    mems = memberships(db, user.id)
    s = AuthSession(
        user_id=user.id,
        token_hash=sha256_hex(token),
        csrf_token=csrf,
        active_tenant_id=mems[0].tenant_id if len(mems) >= 1 and not user.is_superadmin else None,
        ip=ip,
        user_agent=(user_agent or "")[:400] or None,
        expires_at=now() + timedelta(hours=settings.SESSION_TTL_HOURS),
    )
    db.add(s)
    with rls_scope(db, bypass=True):
        audit(db, "auth.login", Actor(user_id=user.id, ip=ip, user_agent=user_agent), entity_type="user", entity_id=user.id)
    db.flush()
    return NewSession(token=token, csrf=csrf, session=s)


def resolve_session(db: Session, token: str | None) -> AuthSession | None:
    if not token:
        return None
    s = db.scalar(select(AuthSession).where(AuthSession.token_hash == sha256_hex(token)))
    if not s or s.revoked_at or s.expires_at <= now() or not s.user.is_active:
        return None
    # sliding expiration, written at most once per 5 minutes to avoid a write per request
    if (now() - s.last_seen_at) > timedelta(minutes=5):
        s.last_seen_at = now()
        s.expires_at = now() + timedelta(hours=settings.SESSION_TTL_HOURS)
        db.commit()
    return s


def revoke_session(db: Session, s: AuthSession) -> None:
    s.revoked_at = now()


def revoke_all_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now())
    )


# ---------------------------------------------------------------- one-time tokens
def issue_user_token(db: Session, user: User, purpose: str, ttl: timedelta) -> str:
    token = new_token(32)
    db.add(UserToken(user_id=user.id, purpose=purpose, token_hash=sha256_hex(token), expires_at=now() + ttl))
    return token


def consume_user_token(db: Session, token: str, purpose: str) -> User:
    t = db.scalar(
        select(UserToken)
        .where(UserToken.token_hash == sha256_hex(token), UserToken.purpose == purpose)
        .with_for_update()
    )
    if not t or t.used_at or t.expires_at <= now():
        raise AppError("El enlace no es válido o ha caducado", "invalid_token", 400)
    t.used_at = now()
    return db.get(User, t.user_id)


def set_password(db: Session, user: User, password: str) -> None:
    problems = password_problems(password)
    if problems:
        raise AppError("La contraseña no es segura", "weak_password", 422, details=problems)
    user.password_hash = hash_password(password)
    user.password_changed_at = now()
    user.failed_logins = 0
    user.locked_until = None
    revoke_all_sessions(db, user.id)


def invite_link(token: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}/aceptar-invitacion?token={token}"


def reset_link(token: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}/restablecer?token={token}"
