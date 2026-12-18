"""Request context: authentication, CSRF, tenant resolution (RLS) and permission checks."""

import hmac
import ipaddress
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db, set_rls
from app.core.errors import AppError, Forbidden, NotFound, Unauthorized
from app.core.permissions import ALL
from app.models import AuthSession, Business, Employee, EmployeeStatus, Tenant, TenantStatus, User
from app.services.audit import Actor
from app.services.auth import resolve_session

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def client_ip(request: Request) -> str | None:
    """Nginx sets X-Real-IP (trusted: the API is only reachable through Nginx). Invalid values → None."""
    raw = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
    try:
        return str(ipaddress.ip_address(raw)) if raw else None
    except ValueError:
        return None


@dataclass
class Ctx:
    db: Session
    request: Request
    session: AuthSession
    user: User
    tenant: Tenant | None = None
    employee: Employee | None = None
    business: Business | None = None
    permissions: set[str] = field(default_factory=set)
    support_mode: bool = False

    @property
    def tenant_id(self) -> uuid.UUID:
        if not self.tenant:
            raise Forbidden("Sin negocio seleccionado", "no_tenant")
        return self.tenant.id

    @property
    def business_id(self) -> uuid.UUID:
        if not self.business:
            raise NotFound("Este espacio todavía no tiene un establecimiento", "no_business")
        return self.business.id

    def actor(self, source: str = "manual") -> Actor:
        return Actor(
            user_id=self.user.id,
            employee_id=self.employee.id if self.employee else None,
            impersonator_user_id=self.user.id if self.support_mode else None,
            ip=client_ip(self.request),
            user_agent=self.request.headers.get("user-agent"),
            source=source,
        )

    def has(self, perm: str) -> bool:
        return perm in self.permissions

    def require(self, *perms: str) -> None:
        missing = [p for p in perms if p not in self.permissions]
        if missing:
            raise Forbidden("No tienes permiso para realizar esta acción", "missing_permission", details=missing)


def _authenticated_session(request: Request, db: Session) -> AuthSession:
    token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    s = resolve_session(db, token)
    if not s:
        raise Unauthorized("Tu sesión ha caducado. Vuelve a iniciar sesión.", "not_authenticated")
    if request.method not in SAFE_METHODS:
        header = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(header, s.csrf_token):
            raise Forbidden("Token CSRF inválido. Recarga la página.", "csrf")
    return s


def current_session(request: Request, db: Session = Depends(get_db)) -> AuthSession:
    return _authenticated_session(request, db)


def platform_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    """Superadmin, platform-wide (RLS bypass). Only for /platform endpoints."""
    s = _authenticated_session(request, db)
    if not s.user.is_superadmin:
        raise Forbidden("Solo para administradores de la plataforma", "superadmin_only")
    set_rls(db, bypass=True)
    return Ctx(db=db, request=request, session=s, user=s.user, permissions=set(ALL))


def tenant_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    """Business-level context. RLS is pinned to one tenant for the whole request."""
    s = _authenticated_session(request, db)
    user = s.user
    support = bool(user.is_superadmin and s.support_tenant_id)
    tenant_id = s.support_tenant_id if support else s.active_tenant_id
    if not tenant_id:
        raise Forbidden("Selecciona un negocio para continuar", "no_tenant")

    set_rls(db, tenant_id=tenant_id)
    tenant = db.get(Tenant, tenant_id)
    if not tenant or tenant.status == TenantStatus.deleted:
        raise Forbidden("Este espacio no existe", "tenant_missing")

    employee = None
    if support:
        permissions = set(ALL)
    else:
        employee = db.scalar(
            select(Employee).where(Employee.tenant_id == tenant_id, Employee.user_id == user.id)
        )
        if not employee or employee.status != EmployeeStatus.active:
            raise Forbidden("No tienes acceso a este negocio", "not_member")
        if tenant.status == TenantStatus.suspended:
            raise AppError("La cuenta de este negocio está suspendida. Contacta con soporte.", "tenant_suspended", 403)
        permissions = employee.role.permission_codes

    business = _resolve_business(db, request, employee)
    return Ctx(
        db=db, request=request, session=s, user=user, tenant=tenant, employee=employee,
        business=business, permissions=permissions, support_mode=support,
    )


def _resolve_business(db: Session, request: Request, employee: Employee | None) -> Business | None:
    requested = request.headers.get("x-business-id")
    if employee and employee.business_id:
        if requested and requested != str(employee.business_id):
            raise Forbidden("No tienes acceso a ese establecimiento", "business_forbidden")
        return db.get(Business, employee.business_id)
    if requested:
        try:
            bid = uuid.UUID(requested)
        except ValueError:
            raise AppError("Cabecera X-Business-Id inválida", "bad_business_id")
        b = db.get(Business, bid)  # RLS guarantees it belongs to the tenant
        if not b:
            raise NotFound("Establecimiento no encontrado")
        return b
    return db.scalar(select(Business).order_by(Business.created_at).limit(1))


def require(*perms: str) -> Callable[..., Ctx]:
    def dep(ctx: Ctx = Depends(tenant_ctx)) -> Ctx:
        ctx.require(*perms)
        return ctx

    return dep
