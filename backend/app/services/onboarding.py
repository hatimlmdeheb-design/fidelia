"""Automatic business provisioning: one call creates the whole environment."""

import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict
from app.models import (
    Business,
    Employee,
    EmployeeStatus,
    LoyaltyProgram,
    Plan,
    ProgramType,
    Reward,
    Subscription,
    SubscriptionStatus,
    Tenant,
    TenantStatus,
    User,
)
from app.schemas.business import BusinessCreate, ProgramIn, RewardIn
from app.services import auth as auth_service
from app.services.audit import Actor, audit
from app.services.messaging.providers import NotConfigured, OutboundMessage, SendError, get_provider
from app.services.seed import system_role

INVITE_TTL = timedelta(days=7)
RESERVED_SLUGS = {"admin", "api", "app", "login", "r", "c", "static", "platform", "www", "help", "soporte"}


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:60] or "negocio"


def unique_slug(db: Session, name: str) -> str:
    base = slugify(name)
    if base in RESERVED_SLUGS:
        base = f"{base}-club"
    slug, n = base, 1
    while db.scalar(select(Business.id).where(Business.slug == slug)):
        n += 1
        slug = f"{base}-{n}"
    return slug


def build_program(tenant_id: uuid.UUID, business_id: uuid.UUID, data: ProgramIn) -> LoyaltyProgram:
    program = LoyaltyProgram(
        tenant_id=tenant_id,
        business_id=business_id,
        **data.model_dump(exclude={"rewards", "accumulation_rules", "redemption_rules"}),
        accumulation_rules=data.accumulation_rules.model_dump(),
        redemption_rules=data.redemption_rules.model_dump(),
    )
    rewards = list(data.rewards)
    if not rewards and data.type in (ProgramType.stamps, ProgramType.visits):
        rewards = [RewardIn(name=data.reward_description or "Recompensa", cost=data.stamps_required)]
    for r in rewards:
        program.rewards.append(Reward(tenant_id=tenant_id, **r.model_dump()))
    return program


@dataclass
class Provisioned:
    tenant: Tenant
    business: Business
    program: LoyaltyProgram
    admin: User
    invite_url: str | None
    invite_sent: bool
    invite_error: str | None


def provision_business(db: Session, data: BusinessCreate, actor: Actor) -> Provisioned:
    """Must run with RLS bypass (superadmin). Single transaction: all or nothing."""
    plan = db.scalar(select(Plan).where(Plan.code == data.plan_code, Plan.is_active.is_(True)))
    if not plan:
        raise AppError("El plan seleccionado no existe o no está activo", "invalid_plan", 422)

    tenant = Tenant(name=data.name, status=data.status, plan_id=plan.id, locale=data.locale, country=data.country)
    db.add(tenant)
    db.flush()

    start = datetime.combine(data.start_date, datetime.min.time(), UTC) if data.start_date else datetime.now(UTC)
    trial = data.trial and plan.trial_days > 0
    db.add(
        Subscription(
            tenant_id=tenant.id,
            plan_id=plan.id,
            status=SubscriptionStatus.trialing if trial else SubscriptionStatus.manual,
            started_at=start,
            trial_end=start + timedelta(days=plan.trial_days) if trial else None,
            current_period_start=start,
            price_monthly_cents=plan.price_monthly_cents,
        )
    )

    business = Business(
        tenant_id=tenant.id,
        slug=unique_slug(db, data.name),
        **data.model_dump(
            include={"name", "legal_name", "tax_id", "sector", "description", "address", "city", "country",
                     "phone", "email", "timezone", "locale", "primary_color", "secondary_color", "text_color"}
        ),
        website=str(data.website) if data.website else None,
        privacy_policy_url=str(data.privacy_policy_url) if data.privacy_policy_url else None,
        registration_fields=data.registration_fields.model_dump(),
        onboarding={"business": True, "program": True},
    )
    db.add(business)
    db.flush()

    program = build_program(tenant.id, business.id, data.program)
    db.add(program)
    from app.services.automation import install_recommended

    install_recommended(db, tenant.id, business.id)  # created disabled; the business turns them on

    admin, invite_url = _attach_admin(db, tenant, business, data.admin_name, str(data.admin_email), "owner")
    db.flush()
    audit(db, "business.created", actor, tenant_id=tenant.id, entity_type="business", entity_id=business.id,
          data={"name": business.name, "plan": plan.code, "admin_email": admin.email})

    sent, error = False, None
    if invite_url:
        sent, error = send_invitation(admin, business.name, invite_url)
    return Provisioned(tenant, business, program, admin, invite_url, sent, error)


def _attach_admin(db: Session, tenant: Tenant, business: Business | None, name: str, email: str, role_code: str):
    email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    invite_url = None
    if user is None:
        user = User(email=email, full_name=name)
        db.add(user)
        db.flush()
    if db.scalar(select(Employee).where(Employee.tenant_id == tenant.id, Employee.user_id == user.id)):
        raise Conflict("Ese usuario ya pertenece a este negocio")
    db.add(
        Employee(
            tenant_id=tenant.id,
            user_id=user.id,
            business_id=None if role_code == "owner" else (business.id if business else None),
            role_id=system_role(db, role_code).id,
            status=EmployeeStatus.active,
            display_name=name,
        )
    )
    if not user.password_hash:  # new user (or never activated): needs to set a password
        token = auth_service.issue_user_token(db, user, "invite", INVITE_TTL)
        invite_url = auth_service.invite_link(token)
    return user, invite_url


def send_invitation(user: User, business_name: str, url: str) -> tuple[bool, str | None]:
    msg = OutboundMessage(
        to=user.email,
        subject=f"Te han invitado a gestionar {business_name}",
        body=(
            f"Hola {user.full_name},\n\nYa tienes acceso al panel de fidelización de {business_name}.\n"
            f"Crea tu contraseña aquí (el enlace caduca en 7 días):\n{url}\n"
        ),
    )
    try:
        get_provider("email").send(msg)
        return True, None
    except (NotConfigured, SendError) as exc:
        return False, str(exc)
