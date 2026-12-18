import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_session
from app.core import ratelimit
from app.core.config import settings
from app.core.db import get_db, rls_scope
from app.core.errors import AppError, Forbidden, Unauthorized
from app.core.security import verify_password
from app.models import AuthSession, Business, Tenant, User
from app.services import auth as auth_service
from app.services.audit import Actor, audit
from app.services.messaging.providers import NotConfigured, OutboundMessage, SendError, get_provider

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class TenantOption(BaseModel):
    tenant_id: uuid.UUID
    name: str
    role: str
    role_name: str


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    is_superadmin: bool
    locale: str
    active_tenant_id: uuid.UUID | None
    support_tenant_id: uuid.UUID | None
    tenants: list[TenantOption]
    permissions: list[str]
    csrf_token: str


def _set_cookies(response: Response, token: str, csrf: str) -> None:
    max_age = settings.SESSION_TTL_HOURS * 3600
    response.set_cookie(settings.SESSION_COOKIE_NAME, token, max_age=max_age, httponly=True,
                        secure=settings.COOKIE_SECURE, samesite="lax", domain=settings.COOKIE_DOMAIN, path="/")
    # readable by the SPA, sent back as X-CSRF-Token header (double submit)
    response.set_cookie(settings.CSRF_COOKIE_NAME, csrf, max_age=max_age, httponly=False,
                        secure=settings.COOKIE_SECURE, samesite="lax", domain=settings.COOKIE_DOMAIN, path="/")


def _clear_cookies(response: Response) -> None:
    for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
        response.delete_cookie(name, domain=settings.COOKIE_DOMAIN, path="/")


def build_me(db: Session, s: AuthSession) -> MeOut:
    user = s.user
    mems = auth_service.memberships(db, user.id)
    with rls_scope(db, bypass=True):
        names = {t.id: t.name for t in db.scalars(select(Tenant).where(Tenant.id.in_([m.tenant_id for m in mems])))}
        perms: list[str] = []
        active = s.support_tenant_id or s.active_tenant_id
        if s.support_tenant_id and user.is_superadmin:
            from app.core.permissions import ALL
            perms = sorted(ALL)
        else:
            m = next((m for m in mems if m.tenant_id == active), None)
            perms = sorted(m.role.permission_codes) if m else []
    return MeOut(
        id=user.id, email=user.email, full_name=user.full_name, is_superadmin=user.is_superadmin,
        locale=user.locale, active_tenant_id=s.active_tenant_id, support_tenant_id=s.support_tenant_id,
        tenants=[TenantOption(tenant_id=m.tenant_id, name=names.get(m.tenant_id, "?"), role=m.role.code,
                              role_name=m.role.name) for m in mems],
        permissions=perms, csrf_token=s.csrf_token,
    )


@router.post("/login", response_model=MeOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    user = auth_service.authenticate(db, body.email, body.password, ip)
    new = auth_service.create_session(db, user, ip, request.headers.get("user-agent"))
    db.commit()
    _set_cookies(response, new.token, new.csrf)
    return build_me(db, new.session)


@router.post("/logout", status_code=204)
def logout(response: Response, s: AuthSession = Depends(current_session), db: Session = Depends(get_db)):
    auth_service.revoke_session(db, s)
    db.commit()
    _clear_cookies(response)


@router.get("/me", response_model=MeOut)
def me(s: AuthSession = Depends(current_session), db: Session = Depends(get_db)):
    return build_me(db, s)


class SwitchTenantIn(BaseModel):
    tenant_id: uuid.UUID


@router.post("/switch-tenant", response_model=MeOut)
def switch_tenant(body: SwitchTenantIn, s: AuthSession = Depends(current_session), db: Session = Depends(get_db)):
    if not any(m.tenant_id == body.tenant_id for m in auth_service.memberships(db, s.user_id)):
        raise Forbidden("No perteneces a ese negocio", "not_member")
    s.active_tenant_id = body.tenant_id
    db.commit()
    return build_me(db, s)


class ForgotIn(BaseModel):
    email: EmailStr


@router.post("/password/forgot", status_code=202)
def forgot_password(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Always answers 202 (no account enumeration). Delivery errors are logged in the audit log."""
    ip = client_ip(request)
    ratelimit.hit(f"forgot:{ip}", "5/900")
    user = db.scalar(select(User).where(User.email == str(body.email).lower(), User.is_active.is_(True)))
    if user:
        token = auth_service.issue_user_token(db, user, "reset", timedelta(hours=1))
        error = None
        try:
            get_provider("email").send(OutboundMessage(
                to=user.email, subject="Restablecer contraseña",
                body=f"Hola {user.full_name},\n\nPara crear una nueva contraseña abre este enlace "
                     f"(caduca en 1 hora):\n{auth_service.reset_link(token)}\n\n"
                     f"Si no lo has solicitado, ignora este mensaje.",
            ))
        except (NotConfigured, SendError) as exc:
            error = str(exc)
        with rls_scope(db, bypass=True):
            audit(db, "auth.password_reset_requested", Actor(user_id=user.id, ip=ip), entity_type="user",
                  entity_id=user.id, data={"email_error": error} if error else {})
        db.commit()
    return {"status": "accepted"}


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=1, max_length=200)


@router.post("/password/reset", status_code=204)
def reset_password(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    ratelimit.hit(f"reset:{client_ip(request)}", "10/900")
    user = auth_service.consume_user_token(db, body.token, "reset")
    auth_service.set_password(db, user, body.password)
    with rls_scope(db, bypass=True):
        audit(db, "auth.password_reset", Actor(user_id=user.id, ip=client_ip(request)), entity_type="user",
              entity_id=user.id)
    db.commit()


@router.post("/invite/accept", response_model=MeOut)
def accept_invite(body: ResetIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ratelimit.hit(f"invite:{client_ip(request)}", "10/900")
    user = auth_service.consume_user_token(db, body.token, "invite")
    auth_service.set_password(db, user, body.password)
    new = auth_service.create_session(db, user, client_ip(request), request.headers.get("user-agent"))
    db.commit()
    _set_cookies(response, new.token, new.csrf)
    return build_me(db, new.session)


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


@router.post("/password/change", status_code=204)
def change_password(body: ChangePasswordIn, request: Request, response: Response,
                    s: AuthSession = Depends(current_session), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, s.user.password_hash):
        raise Unauthorized("La contraseña actual no es correcta", "invalid_credentials")
    auth_service.set_password(db, s.user, body.new_password)  # revokes all sessions
    new = auth_service.create_session(db, s.user, client_ip(request), request.headers.get("user-agent"))
    db.commit()
    _set_cookies(response, new.token, new.csrf)
