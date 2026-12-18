"""Business admin: settings, branding, program, rewards, employees, QR."""

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.api.deps import Ctx, require, tenant_ctx
from app.core.db import rls_scope
from app.core.errors import AppError, Conflict, NotFound
from app.core.permissions import PERMISSIONS
from app.models import Employee, EmployeeStatus, LoyaltyProgram, Reward, Role, RolePermission, User
from app.schemas.business import BusinessOut, BusinessUpdate, ProgramIn, ProgramOut, RewardIn, RewardOut
from app.services import auth as auth_service
from app.services import plans, qr, storage
from app.services.audit import audit
from app.services.onboarding import build_program, send_invitation
from app.services.serializers import business_out

router = APIRouter(prefix="/business", tags=["business"])


@router.get("", response_model=BusinessOut)
def get_business(ctx: Ctx = Depends(tenant_ctx)):
    return business_out(ctx.business) if ctx.business else _no_business()


def _no_business():
    raise NotFound("Este espacio todavía no tiene establecimiento", "no_business")


@router.get("/context")
def context(ctx: Ctx = Depends(tenant_ctx)):
    plan = plans.plan_of(ctx.db, ctx.tenant)
    return {
        "tenant": {"id": ctx.tenant.id, "name": ctx.tenant.name, "status": ctx.tenant.status},
        "business": business_out(ctx.business) if ctx.business else None,
        "plan": None if not plan else {"code": plan.code, "name": plan.name, "features": plan.features,
                                       "limits": plan.limits},
        "permissions": sorted(ctx.permissions),
        "support_mode": ctx.support_mode,
        "employee": None if not ctx.employee else {"id": ctx.employee.id, "role": ctx.employee.role.code},
    }


@router.patch("", response_model=BusinessOut)
def update_business(body: BusinessUpdate, ctx: Ctx = Depends(require("business.manage"))):
    b = ctx.business or _no_business()
    changes = body.model_dump(exclude_unset=True, mode="json")
    for k, v in changes.items():
        setattr(b, k, v)
    b.onboarding = {**(b.onboarding or {}), "business": True}
    audit(ctx.db, "business.updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="business",
          entity_id=b.id, data={"fields": sorted(changes)})
    ctx.db.commit()
    return business_out(b)


@router.post("/logo", response_model=BusinessOut)
async def upload_logo(file: UploadFile = File(...), ctx: Ctx = Depends(require("business.manage"))):
    b = ctx.business or _no_business()
    old = b.logo_path
    b.logo_path = storage.save_image(await file.read(), f"{b.tenant_id}/logos", (660, 660))
    b.onboarding = {**(b.onboarding or {}), "logo": True}
    audit(ctx.db, "business.logo_updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="business", entity_id=b.id)
    ctx.db.commit()
    storage.delete(old)
    return business_out(b)


@router.post("/card-image", response_model=BusinessOut)
async def upload_card_image(file: UploadFile = File(...), ctx: Ctx = Depends(require("business.manage"))):
    b = ctx.business or _no_business()
    old = b.card_image_path
    b.card_image_path = storage.save_image(await file.read(), f"{b.tenant_id}/cards", (1125, 432))
    audit(ctx.db, "business.card_image_updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="business",
          entity_id=b.id)
    ctx.db.commit()
    storage.delete(old)
    return business_out(b)


@router.get("/qr")
def registration_qr(fmt: str = Query("png", pattern="^(png|svg)$"), ctx: Ctx = Depends(require("qr.download"))):
    b = ctx.business or _no_business()
    url = qr.registration_url(b.slug)
    b.onboarding = {**(b.onboarding or {}), "qr": True}
    ctx.db.commit()
    if fmt == "svg":
        return Response(qr.svg(url), media_type="image/svg+xml",
                        headers={"Content-Disposition": f'attachment; filename="qr-{b.slug}.svg"'})
    return Response(qr.png(url, box_size=20), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="qr-{b.slug}.png"'})


# ---------------------------------------------------------------- program & rewards
def _program(ctx: Ctx, program_id: uuid.UUID | None = None) -> LoyaltyProgram:
    stmt = select(LoyaltyProgram).where(LoyaltyProgram.business_id == ctx.business_id)
    if program_id:
        stmt = stmt.where(LoyaltyProgram.id == program_id)
    p = ctx.db.scalar(stmt.order_by(LoyaltyProgram.created_at).limit(1))
    if not p:
        raise NotFound("Programa no encontrado")
    return p


@router.get("/programs", response_model=list[ProgramOut])
def list_programs(ctx: Ctx = Depends(tenant_ctx)):
    return ctx.db.scalars(select(LoyaltyProgram).where(LoyaltyProgram.business_id == ctx.business_id)
                          .order_by(LoyaltyProgram.created_at)).all()


@router.post("/programs", response_model=ProgramOut, status_code=201)
def create_program(body: ProgramIn, ctx: Ctx = Depends(require("program.manage"))):
    plans.check_live_limit(ctx.db, ctx.tenant, "max_programs")
    if body.type.value != "stamps":
        plans.require_feature(ctx.db, ctx.tenant, "points", "Los programas de puntos")
    p = build_program(ctx.tenant_id, ctx.business_id, body)
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx.db, "program.created", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="program", entity_id=p.id)
    ctx.db.commit()
    return p


class ProgramUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    stamps_required: int | None = Field(None, ge=1, le=100)
    points_per_visit: int | None = Field(None, ge=0)
    points_per_currency_unit: int | None = Field(None, ge=0)
    spend_goal_cents: int | None = Field(None, ge=100)
    reward_description: str | None = None
    terms: str | None = None
    welcome_stamps: int | None = Field(None, ge=0, le=50)
    welcome_points: int | None = Field(None, ge=0)
    card_expiry_days: int | None = None
    reward_expiry_days: int | None = None
    accumulation_rules: dict | None = None
    redemption_rules: dict | None = None
    allow_multiple_cards: bool | None = None
    is_active: bool | None = None
    design: dict | None = None


@router.patch("/programs/{program_id}", response_model=ProgramOut)
def update_program(program_id: uuid.UUID, body: ProgramUpdate, ctx: Ctx = Depends(require("program.manage"))):
    """Type cannot change once cards exist (it would reinterpret balances). Existing balances are kept."""
    p = _program(ctx, program_id)
    changes = body.model_dump(exclude_unset=True)
    if "accumulation_rules" in changes:
        from app.schemas.business import AccumulationRules
        changes["accumulation_rules"] = AccumulationRules(**changes["accumulation_rules"]).model_dump()
    if "redemption_rules" in changes:
        from app.schemas.business import RedemptionRules
        changes["redemption_rules"] = RedemptionRules(**changes["redemption_rules"]).model_dump()
    merged_welcome = changes.get("welcome_stamps", p.welcome_stamps)
    merged_required = changes.get("stamps_required", p.stamps_required)
    if merged_required and merged_welcome >= merged_required:
        raise AppError("Los sellos de bienvenida deben ser menos que los necesarios", "invalid_program", 422)
    for k, v in changes.items():
        setattr(p, k, v)
    ctx.business.onboarding = {**(ctx.business.onboarding or {}), "program": True}
    audit(ctx.db, "program.updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="program", entity_id=p.id,
          data={"changes": {k: v for k, v in changes.items() if k != "design"}})
    ctx.db.commit()
    ctx.db.refresh(p)
    return p


@router.post("/programs/{program_id}/rewards", response_model=RewardOut, status_code=201)
def add_reward(program_id: uuid.UUID, body: RewardIn, ctx: Ctx = Depends(require("program.manage"))):
    p = _program(ctx, program_id)
    r = Reward(tenant_id=ctx.tenant_id, program_id=p.id, **body.model_dump())
    ctx.db.add(r)
    ctx.db.flush()
    ctx.business.onboarding = {**(ctx.business.onboarding or {}), "rewards": True}
    audit(ctx.db, "reward.created", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="reward", entity_id=r.id)
    ctx.db.commit()
    return r


@router.put("/rewards/{reward_id}", response_model=RewardOut)
def update_reward(reward_id: uuid.UUID, body: RewardIn, ctx: Ctx = Depends(require("program.manage"))):
    r = ctx.db.get(Reward, reward_id)
    if not r or r.program.business_id != ctx.business_id:
        raise NotFound("Recompensa no encontrada")
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    audit(ctx.db, "reward.updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="reward", entity_id=r.id)
    ctx.db.commit()
    return r


# ---------------------------------------------------------------- employees & roles
class EmployeeIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    role_id: uuid.UUID
    business_id: uuid.UUID | None = None


class EmployeeUpdate(BaseModel):
    role_id: uuid.UUID | None = None
    status: EmployeeStatus | None = None
    display_name: str | None = None


def _employee_out(e: Employee) -> dict:
    return {"id": e.id, "user_id": e.user_id, "name": e.display_name or e.user.full_name, "email": e.user.email,
            "role": {"id": e.role.id, "code": e.role.code, "name": e.role.name}, "status": e.status,
            "business_id": e.business_id, "activated": bool(e.user.password_hash),
            "last_login_at": e.user.last_login_at, "created_at": e.created_at}


@router.get("/employees")
def list_employees(ctx: Ctx = Depends(require("employees.manage"))):
    rows = ctx.db.scalars(select(Employee).where(Employee.tenant_id == ctx.tenant_id).order_by(Employee.created_at))
    return [_employee_out(e) for e in rows]


def _role(ctx: Ctx, role_id: uuid.UUID) -> Role:
    role = ctx.db.get(Role, role_id)  # RLS: system roles or this tenant's roles only
    if not role:
        raise NotFound("Rol no encontrado")
    return role


@router.post("/employees", status_code=201)
def invite_employee(body: EmployeeIn, ctx: Ctx = Depends(require("employees.manage"))):
    role = _role(ctx, body.role_id)
    if role.code == "owner" and not (ctx.support_mode or (ctx.employee and ctx.employee.role.code == "owner")):
        raise AppError("Solo un propietario puede añadir otro propietario", "owner_only", 403)
    plans.check_live_limit(ctx.db, ctx.tenant, "max_employees")
    email = str(body.email).lower()
    with rls_scope(ctx.db, bypass=True):  # users are global; look up by email only
        user = ctx.db.scalar(select(User).where(User.email == email))
        if not user:
            user = User(email=email, full_name=body.full_name)
            ctx.db.add(user)
            ctx.db.flush()
    if ctx.db.scalar(select(Employee).where(Employee.tenant_id == ctx.tenant_id, Employee.user_id == user.id)):
        raise Conflict("Esta persona ya forma parte del equipo")
    e = Employee(tenant_id=ctx.tenant_id, user_id=user.id, role_id=role.id, display_name=body.full_name,
                 business_id=body.business_id or (ctx.business_id if role.code == "staff" else None))
    ctx.db.add(e)
    invite_url = None
    if not user.password_hash:
        invite_url = auth_service.invite_link(auth_service.issue_user_token(ctx.db, user, "invite", timedelta(days=7)))
    ctx.db.flush()
    ctx.business.onboarding = {**(ctx.business.onboarding or {}), "employees": True}
    audit(ctx.db, "employee.invited", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="employee", entity_id=e.id,
          data={"email": email, "role": role.code})
    ctx.db.commit()
    sent, err = send_invitation(user, ctx.business.name, invite_url) if invite_url else (False, None)
    return {**_employee_out(e), "invite_url": invite_url, "invite_email_sent": sent, "invite_email_error": err}


@router.patch("/employees/{employee_id}")
def update_employee(employee_id: uuid.UUID, body: EmployeeUpdate, ctx: Ctx = Depends(require("employees.manage"))):
    e = ctx.db.get(Employee, employee_id)
    if not e:
        raise NotFound("Empleado no encontrado")
    if ctx.employee and e.id == ctx.employee.id:
        raise AppError("No puedes cambiar tu propio rol o estado", "self_action", 403)
    changes = body.model_dump(exclude_unset=True)
    if "role_id" in changes:
        role = _role(ctx, body.role_id)
        e.role_id = role.id
    if "status" in changes:
        e.status = body.status
        if body.status == EmployeeStatus.disabled:
            auth_service.revoke_all_sessions(ctx.db, e.user_id)
    if "display_name" in changes:
        e.display_name = body.display_name
    _ensure_an_owner_remains(ctx)
    audit(ctx.db, "employee.updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="employee", entity_id=e.id,
          data={k: str(v) for k, v in changes.items()})
    ctx.db.commit()
    ctx.db.refresh(e)
    return _employee_out(e)


def _ensure_an_owner_remains(ctx: Ctx) -> None:
    ctx.db.flush()
    owners = ctx.db.scalars(select(Employee).join(Role).where(
        Employee.tenant_id == ctx.tenant_id, Role.code == "owner", Role.tenant_id.is_(None),
        Employee.status == EmployeeStatus.active)).all()
    if not owners:
        raise AppError("Debe quedar al menos un propietario activo", "last_owner", 422)


@router.get("/roles")
def list_roles(ctx: Ctx = Depends(require("employees.manage"))):
    roles = ctx.db.scalars(select(Role).order_by(Role.is_system.desc(), Role.name)).all()
    return [{"id": r.id, "code": r.code, "name": r.name, "is_system": r.is_system,
             "permissions": sorted(r.permission_codes)} for r in roles]


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    permissions: list[str]


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, ctx: Ctx = Depends(require("employees.manage"))):
    unknown = set(body.permissions) - set(PERMISSIONS)
    if unknown:
        raise AppError("Permisos desconocidos", "unknown_permissions", 422, details=sorted(unknown))
    if not set(body.permissions) <= ctx.permissions:
        raise AppError("No puedes conceder permisos que no tienes", "privilege_escalation", 403)
    code = f"custom_{uuid.uuid4().hex[:8]}"
    role = Role(tenant_id=ctx.tenant_id, code=code, name=body.name, is_system=False)
    ctx.db.add(role)
    ctx.db.flush()
    for p in sorted(set(body.permissions)):
        ctx.db.add(RolePermission(role_id=role.id, permission_code=p))
    audit(ctx.db, "role.created", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="role", entity_id=role.id,
          data={"permissions": sorted(body.permissions)})
    ctx.db.commit()
    return {"id": role.id, "code": code, "name": role.name, "permissions": sorted(set(body.permissions))}


@router.get("/permissions")
def permissions_catalogue(ctx: Ctx = Depends(require("employees.manage"))):
    return [{"code": k, "description": v} for k, v in PERMISSIONS.items()]
