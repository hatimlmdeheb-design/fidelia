"""Superadmin endpoints (RLS bypass). Every mutating action is audited."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select

from app.api.deps import Ctx, platform_ctx
from app.core.errors import AppError, Conflict, NotFound
from app.core.permissions import ALL
from app.models import (
    AuditLog,
    AuthSession,
    Business,
    Campaign,
    CampaignStatus,
    Customer,
    CustomerStatus,
    Employee,
    LoyaltyCard,
    LoyaltyProgram,
    LoyaltyTransaction,
    Plan,
    RedemptionStatus,
    RewardRedemption,
    Subscription,
    SubscriptionStatus,
    Tenant,
    TenantStatus,
    TxType,
    User,
)
from app.schemas.business import BusinessCreate, BusinessCreatedOut, BusinessOut, BusinessUpdate, ProgramOut
from app.services import auth as auth_service
from app.services import qr, storage
from app.services.audit import audit
from app.services.onboarding import provision_business
from app.services.serializers import business_out

router = APIRouter(prefix="/platform", tags=["platform"])


# ---------------------------------------------------------------- overview
@router.get("/overview")
def overview(ctx: Ctx = Depends(platform_ctx)):
    db = ctx.db
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    by_status = dict(db.execute(select(Tenant.status, func.count()).group_by(Tenant.status)).all())
    stamps = db.scalar(select(func.coalesce(func.sum(LoyaltyTransaction.stamps_delta), 0))
                       .where(LoyaltyTransaction.type == TxType.stamp_added))
    redeemed = db.scalar(select(func.count()).select_from(RewardRedemption)
                         .where(RewardRedemption.status == RedemptionStatus.redeemed))
    active_subs = db.execute(
        select(func.count(), func.coalesce(func.sum(Subscription.price_monthly_cents), 0))
        .where(Subscription.status.in_([SubscriptionStatus.active, SubscriptionStatus.manual]))
    ).one()
    trialing = db.scalar(select(func.count()).select_from(Subscription)
                         .where(Subscription.status == SubscriptionStatus.trialing))
    return {
        "businesses_total": db.scalar(select(func.count()).select_from(Business)),
        "tenants_by_status": {k.value: v for k, v in by_status.items()},
        "tenants_active": by_status.get(TenantStatus.active, 0),
        "tenants_pending": by_status.get(TenantStatus.pending, 0),
        "tenants_suspended": by_status.get(TenantStatus.suspended, 0),
        "customers_total": db.scalar(select(func.count()).select_from(Customer)
                                     .where(Customer.status != CustomerStatus.erased)),
        "customers_this_month": db.scalar(select(func.count()).select_from(Customer)
                                          .where(Customer.created_at >= month_start)),
        "cards_issued": db.scalar(select(func.count()).select_from(LoyaltyCard)),
        "stamps_granted": stamps,
        "rewards_redeemed": redeemed,
        "campaigns_sent": db.scalar(select(func.count()).select_from(Campaign)
                                    .where(Campaign.status == CampaignStatus.sent)),
        "subscriptions_active": active_subs[0],
        "subscriptions_trialing": trialing,
        # MRR = sum of monthly price of paying subscriptions (trials excluded)
        "mrr_cents": active_subs[1],
    }


# ---------------------------------------------------------------- businesses
class BusinessRow(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    slug: str
    sector: str | None
    city: str | None
    tenant_status: TenantStatus
    plan_code: str | None
    subscription_status: str | None
    customers: int
    cards: int
    created_at: datetime
    logo_url: str | None


@router.get("/businesses")
def list_businesses(
    ctx: Ctx = Depends(platform_ctx),
    q: str | None = Query(None, max_length=100),
    status: TenantStatus | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    db = ctx.db
    customers_sq = (select(Customer.business_id, func.count().label("n")).where(Customer.status != CustomerStatus.erased)
                    .group_by(Customer.business_id).subquery())
    cards_sq = select(LoyaltyCard.business_id, func.count().label("n")).group_by(LoyaltyCard.business_id).subquery()
    sub_sq = (select(Subscription.tenant_id, Subscription.status)
              .distinct(Subscription.tenant_id).order_by(Subscription.tenant_id, Subscription.created_at.desc())
              .subquery())
    stmt = (
        select(Business, Tenant.status, Plan.code, sub_sq.c.status,
               func.coalesce(customers_sq.c.n, 0), func.coalesce(cards_sq.c.n, 0))
        .join(Tenant, Tenant.id == Business.tenant_id)
        .outerjoin(Plan, Plan.id == Tenant.plan_id)
        .outerjoin(sub_sq, sub_sq.c.tenant_id == Tenant.id)
        .outerjoin(customers_sq, customers_sq.c.business_id == Business.id)
        .outerjoin(cards_sq, cards_sq.c.business_id == Business.id)
    )
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Business.name.ilike(like), Business.city.ilike(like), Business.email.ilike(like)))
    if status:
        stmt = stmt.where(Tenant.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(Business.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    items = [
        BusinessRow(id=b.id, tenant_id=b.tenant_id, name=b.name, slug=b.slug, sector=b.sector, city=b.city,
                    tenant_status=ts, plan_code=pc, subscription_status=ss.value if ss else None,
                    customers=nc, cards=nk, created_at=b.created_at, logo_url=storage.public_url(b.logo_path))
        for b, ts, pc, ss, nc, nk in rows
    ]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/businesses", response_model=BusinessCreatedOut, status_code=201)
def create_business(body: BusinessCreate, ctx: Ctx = Depends(platform_ctx)):
    result = provision_business(ctx.db, body, ctx.actor())
    ctx.db.commit()
    return BusinessCreatedOut(
        tenant_id=result.tenant.id,
        business=business_out(result.business),
        program=ProgramOut.model_validate(result.program),
        admin_user_id=result.admin.id,
        admin_invite_url=result.invite_url,
        invite_email_sent=result.invite_sent,
        invite_email_error=result.invite_error,
        registration_url=qr.registration_url(result.business.slug),
        qr_png_url=f"/api/v1/platform/businesses/{result.business.id}/qr.png",
    )


def _business(ctx: Ctx, business_id: uuid.UUID) -> Business:
    b = ctx.db.get(Business, business_id)
    if not b:
        raise NotFound("Negocio no encontrado")
    return b


@router.get("/businesses/{business_id}")
def get_business(business_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    db = ctx.db
    b = _business(ctx, business_id)
    tenant = db.get(Tenant, b.tenant_id)
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == tenant.id)
                    .order_by(Subscription.created_at.desc()).limit(1))
    programs = db.scalars(select(LoyaltyProgram).where(LoyaltyProgram.business_id == b.id)).all()
    employees = db.scalars(select(Employee).where(Employee.tenant_id == tenant.id)).all()
    stats = {
        "customers": db.scalar(select(func.count()).select_from(Customer).where(Customer.business_id == b.id,
                                                                               Customer.status != CustomerStatus.erased)),
        "cards": db.scalar(select(func.count()).select_from(LoyaltyCard).where(LoyaltyCard.business_id == b.id)),
        "stamps": db.scalar(select(func.coalesce(func.sum(LoyaltyTransaction.stamps_delta), 0)).where(
            LoyaltyTransaction.business_id == b.id, LoyaltyTransaction.type == TxType.stamp_added)),
        "redeemed": db.scalar(select(func.count()).select_from(RewardRedemption).where(
            RewardRedemption.business_id == b.id, RewardRedemption.status == RedemptionStatus.redeemed)),
    }
    return {
        "business": business_out(b),
        "tenant": {"id": tenant.id, "name": tenant.name, "status": tenant.status,
                   "plan_code": tenant.plan.code if tenant.plan else None,
                   "suspended_reason": tenant.suspended_reason,
                   "deletion_requested_at": tenant.deletion_requested_at},
        "subscription": None if not sub else {
            "status": sub.status, "plan_code": sub.plan.code, "trial_end": sub.trial_end,
            "current_period_end": sub.current_period_end, "price_monthly_cents": sub.price_monthly_cents,
            "stripe_subscription_id": sub.stripe_subscription_id},
        "programs": [ProgramOut.model_validate(p) for p in programs],
        "employees": [{"id": e.id, "user_id": e.user_id, "name": e.display_name or e.user.full_name, "email": e.user.email,
                       "role": e.role.code, "status": e.status, "activated": bool(e.user.password_hash)}
                      for e in employees],
        "stats": stats,
    }


@router.patch("/businesses/{business_id}", response_model=BusinessOut)
def update_business(business_id: uuid.UUID, body: BusinessUpdate, ctx: Ctx = Depends(platform_ctx)):
    b = _business(ctx, business_id)
    changes = body.model_dump(exclude_unset=True, mode="json")
    for k, v in changes.items():
        setattr(b, k, v)
    audit(ctx.db, "business.updated", ctx.actor(), tenant_id=b.tenant_id, entity_type="business",
          entity_id=b.id, data={"fields": sorted(changes)})
    ctx.db.commit()
    return business_out(b)


@router.post("/businesses/{business_id}/logo", response_model=BusinessOut)
async def upload_logo(business_id: uuid.UUID, file: UploadFile = File(...), ctx: Ctx = Depends(platform_ctx)):
    b = _business(ctx, business_id)
    raw = await file.read()
    old = b.logo_path
    b.logo_path = storage.save_image(raw, f"{b.tenant_id}/logos", (660, 660))
    audit(ctx.db, "business.logo_updated", ctx.actor(), tenant_id=b.tenant_id, entity_type="business", entity_id=b.id)
    ctx.db.commit()
    storage.delete(old)
    return business_out(b)


@router.get("/businesses/{business_id}/qr.png")
def business_qr(business_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    from fastapi.responses import Response

    b = _business(ctx, business_id)
    return Response(qr.png(qr.registration_url(b.slug)), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="qr-{b.slug}.png"'})


class StatusChange(BaseModel):
    reason: str | None = Field(None, max_length=500)


def _set_tenant_status(ctx: Ctx, tenant_id: uuid.UUID, status: TenantStatus, reason: str | None) -> Tenant:
    tenant = ctx.db.get(Tenant, tenant_id)
    if not tenant or tenant.status == TenantStatus.deleted:
        raise NotFound("Cuenta no encontrada")
    previous = tenant.status
    tenant.status = status
    tenant.suspended_reason = reason if status == TenantStatus.suspended else None
    if status == TenantStatus.suspended:
        # cut access immediately: revoke sessions of the tenant's users that point to it
        ctx.db.query(AuthSession).filter(AuthSession.active_tenant_id == tenant.id,
                                         AuthSession.revoked_at.is_(None)).update(
            {AuthSession.revoked_at: datetime.now(UTC)}, synchronize_session=False)
    audit(ctx.db, f"tenant.{status.value}", ctx.actor(), tenant_id=tenant.id, entity_type="tenant",
          entity_id=tenant.id, data={"from": previous.value, "reason": reason})
    return tenant


@router.post("/tenants/{tenant_id}/suspend")
def suspend_tenant(tenant_id: uuid.UUID, body: StatusChange, ctx: Ctx = Depends(platform_ctx)):
    t = _set_tenant_status(ctx, tenant_id, TenantStatus.suspended, body.reason)
    ctx.db.commit()
    return {"status": t.status}


@router.post("/tenants/{tenant_id}/activate")
def activate_tenant(tenant_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    t = _set_tenant_status(ctx, tenant_id, TenantStatus.active, None)
    t.deletion_requested_at = None
    ctx.db.commit()
    return {"status": t.status}


class DeleteRequest(BaseModel):
    confirm_name: str
    reason: str = Field(min_length=3, max_length=500)


DELETION_GRACE_DAYS = 30


@router.post("/tenants/{tenant_id}/delete")
def request_tenant_deletion(tenant_id: uuid.UUID, body: DeleteRequest, ctx: Ctx = Depends(platform_ctx)):
    """Safe deletion: suspend now, purge after a grace period (job `purge_deleted_tenants`).
    Requires typing the exact account name."""
    tenant = ctx.db.get(Tenant, tenant_id)
    if not tenant:
        raise NotFound("Cuenta no encontrada")
    if body.confirm_name.strip() != tenant.name:
        raise AppError("El nombre no coincide. Escribe el nombre exacto para confirmar.", "confirmation_mismatch", 422)
    _set_tenant_status(ctx, tenant_id, TenantStatus.suspended, f"Eliminación solicitada: {body.reason}")
    tenant.deletion_requested_at = datetime.now(UTC)
    audit(ctx.db, "tenant.deletion_requested", ctx.actor(), tenant_id=tenant.id, entity_type="tenant",
          entity_id=tenant.id, data={"reason": body.reason, "purge_after_days": DELETION_GRACE_DAYS})
    ctx.db.commit()
    return {"status": "deletion_scheduled",
            "purge_after": (tenant.deletion_requested_at + timedelta(days=DELETION_GRACE_DAYS)).isoformat()}


class PlanChange(BaseModel):
    plan_code: str


@router.post("/tenants/{tenant_id}/plan")
def change_plan(tenant_id: uuid.UUID, body: PlanChange, ctx: Ctx = Depends(platform_ctx)):
    tenant = ctx.db.get(Tenant, tenant_id)
    plan = ctx.db.scalar(select(Plan).where(Plan.code == body.plan_code))
    if not tenant or not plan:
        raise NotFound("Cuenta o plan no encontrado")
    old = tenant.plan.code if tenant.plan else None
    tenant.plan_id = plan.id
    sub = ctx.db.scalar(select(Subscription).where(Subscription.tenant_id == tenant.id)
                        .order_by(Subscription.created_at.desc()).limit(1))
    if sub and not sub.stripe_subscription_id:
        sub.plan_id = plan.id
        sub.price_monthly_cents = plan.price_monthly_cents
    audit(ctx.db, "tenant.plan_changed", ctx.actor(), tenant_id=tenant.id, entity_type="tenant",
          entity_id=tenant.id, data={"from": old, "to": plan.code})
    ctx.db.commit()
    return {"plan_code": plan.code}


# ---------------------------------------------------------------- support mode
@router.post("/support/{tenant_id}/enter")
def enter_support(tenant_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    tenant = ctx.db.get(Tenant, tenant_id)
    if not tenant or tenant.status == TenantStatus.deleted:
        raise NotFound("Cuenta no encontrada")
    ctx.session.support_tenant_id = tenant.id
    audit(ctx.db, "support.enter", ctx.actor(), tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id)
    ctx.db.commit()
    return {"support_tenant_id": tenant.id}


@router.post("/support/exit")
def exit_support(ctx: Ctx = Depends(platform_ctx)):
    tid = ctx.session.support_tenant_id
    ctx.session.support_tenant_id = None
    if tid:
        audit(ctx.db, "support.exit", ctx.actor(), tenant_id=tid, entity_type="tenant", entity_id=tid)
    ctx.db.commit()
    return {"support_tenant_id": None}


# ---------------------------------------------------------------- plans
class PlanIn(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_-]{2,40}$")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    price_monthly_cents: int = Field(ge=0)
    currency: str = "EUR"
    trial_days: int = Field(14, ge=0, le=365)
    stripe_price_id: str | None = None
    limits: dict[str, int | None] = Field(default_factory=dict)
    features: dict[str, bool] = Field(default_factory=dict)
    is_active: bool = True
    is_public: bool = True
    sort_order: int = 0


class PlanOut(PlanIn):
    id: uuid.UUID
    model_config = {"from_attributes": True}


@router.get("/plans", response_model=list[PlanOut])
def list_plans(ctx: Ctx = Depends(platform_ctx)):
    return ctx.db.scalars(select(Plan).order_by(Plan.sort_order)).all()


@router.post("/plans", response_model=PlanOut, status_code=201)
def create_plan(body: PlanIn, ctx: Ctx = Depends(platform_ctx)):
    if ctx.db.scalar(select(Plan).where(Plan.code == body.code)):
        raise Conflict("Ya existe un plan con ese código")
    plan = Plan(**body.model_dump())
    ctx.db.add(plan)
    audit(ctx.db, "plan.created", ctx.actor(), entity_type="plan", entity_id=body.code, data=body.model_dump())
    ctx.db.commit()
    return plan


@router.put("/plans/{plan_id}", response_model=PlanOut)
def update_plan(plan_id: uuid.UUID, body: PlanIn, ctx: Ctx = Depends(platform_ctx)):
    plan = ctx.db.get(Plan, plan_id)
    if not plan:
        raise NotFound("Plan no encontrado")
    for k, v in body.model_dump().items():
        setattr(plan, k, v)
    audit(ctx.db, "plan.updated", ctx.actor(), entity_type="plan", entity_id=plan.code, data=body.model_dump())
    ctx.db.commit()
    return plan


# ---------------------------------------------------------------- platform users
class AdminUserIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)


@router.get("/admins")
def list_admins(ctx: Ctx = Depends(platform_ctx)):
    users = ctx.db.scalars(select(User).where(User.is_superadmin.is_(True)).order_by(User.created_at)).all()
    return [{"id": u.id, "email": u.email, "full_name": u.full_name, "is_active": u.is_active,
             "last_login_at": u.last_login_at, "activated": bool(u.password_hash)} for u in users]


@router.post("/admins", status_code=201)
def create_admin(body: AdminUserIn, ctx: Ctx = Depends(platform_ctx)):
    from app.services.onboarding import send_invitation

    email = str(body.email).lower()
    user = ctx.db.scalar(select(User).where(User.email == email))
    if user and user.is_superadmin:
        raise Conflict("Ese usuario ya es administrador")
    if not user:
        user = User(email=email, full_name=body.full_name)
        ctx.db.add(user)
        ctx.db.flush()
    user.is_superadmin = True
    invite = None
    if not user.password_hash:
        invite = auth_service.invite_link(auth_service.issue_user_token(ctx.db, user, "invite", timedelta(days=7)))
    audit(ctx.db, "platform.admin_added", ctx.actor(), entity_type="user", entity_id=user.id, data={"email": email})
    ctx.db.commit()
    sent, err = send_invitation(user, "la plataforma", invite) if invite else (False, None)
    return {"id": user.id, "invite_url": invite, "invite_email_sent": sent, "invite_email_error": err}


@router.post("/admins/{user_id}/deactivate")
def deactivate_admin(user_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    if user_id == ctx.user.id:
        raise AppError("No puedes desactivarte a ti mismo", "self_action")
    user = ctx.db.get(User, user_id)
    if not user or not user.is_superadmin:
        raise NotFound("Administrador no encontrado")
    user.is_superadmin = False
    auth_service.revoke_all_sessions(ctx.db, user.id)
    audit(ctx.db, "platform.admin_removed", ctx.actor(), entity_type="user", entity_id=user.id)
    ctx.db.commit()
    return {"ok": True}


@router.post("/users/{user_id}/reset-link")
def admin_reset_link(user_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    """Support tool: generate a one-time password link to hand over through a verified channel."""
    user = ctx.db.get(User, user_id)
    if not user:
        raise NotFound("Usuario no encontrado")
    purpose = "reset" if user.password_hash else "invite"
    token = auth_service.issue_user_token(ctx.db, user, purpose, timedelta(hours=24))
    audit(ctx.db, "support.reset_link_issued", ctx.actor(), entity_type="user", entity_id=user.id)
    ctx.db.commit()
    url = auth_service.reset_link(token) if purpose == "reset" else auth_service.invite_link(token)
    return {"url": url, "expires_in_hours": 24}


# ---------------------------------------------------------------- audit
@router.get("/audit")
def audit_log(
    ctx: Ctx = Depends(platform_ctx),
    tenant_id: uuid.UUID | None = None,
    action: str | None = Query(None, max_length=80),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    stmt = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.actor_user_id)
    if tenant_id:
        stmt = stmt.where(AuditLog.tenant_id == tenant_id)
    if action:
        stmt = stmt.where(AuditLog.action.startswith(action))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.execute(stmt.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {
        "items": [{"id": a.id, "tenant_id": a.tenant_id, "actor_email": email, "action": a.action,
                   "entity_type": a.entity_type, "entity_id": a.entity_id, "data": a.data,
                   "impersonated": a.impersonator_user_id is not None, "ip": str(a.ip) if a.ip else None,
                   "created_at": a.created_at} for a, email in rows],
        "total": total, "page": page, "page_size": page_size,
    }


@router.get("/permissions")
def permission_catalogue(ctx: Ctx = Depends(platform_ctx)):
    return sorted(ALL)
