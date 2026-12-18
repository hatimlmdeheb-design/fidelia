"""Plan features and limits. Every limit check in the app goes through this module."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import LimitExceeded
from app.models import (
    Customer,
    CustomerStatus,
    Employee,
    EmployeeStatus,
    LoyaltyProgram,
    Plan,
    Tenant,
    UsageCounter,
)

# Default catalogue used only to seed an empty database. Edit plans from the superadmin panel.
DEFAULT_PLANS = [
    {
        "code": "starter", "name": "Starter", "price_monthly_cents": 2900, "trial_days": 14, "sort_order": 1,
        "description": "Una tarjeta de sellos, QR de captación y gestión básica de clientes.",
        "limits": {"max_customers": 500, "max_employees": 3, "max_programs": 1, "max_campaigns_month": 0,
                   "max_email_month": 0, "max_sms_month": 0, "max_whatsapp_month": 0, "ai_requests_month": 3},
        "features": {"stamps": True, "points": False, "marketing": False, "segmentation": False,
                     "automations": False, "advanced_automations": False, "advanced_stats": False,
                     "multichannel": False, "export": True},
    },
    {
        "code": "business", "name": "Business", "price_monthly_cents": 5900, "trial_days": 14, "sort_order": 2,
        "description": "Marketing por email, segmentación, automatizaciones básicas y estadísticas avanzadas.",
        "limits": {"max_customers": 3000, "max_employees": 10, "max_programs": 2, "max_campaigns_month": 8,
                   "max_email_month": 10000, "max_sms_month": 0, "max_whatsapp_month": 0, "ai_requests_month": 20},
        "features": {"stamps": True, "points": True, "marketing": True, "segmentation": True,
                     "automations": True, "advanced_automations": False, "advanced_stats": True,
                     "multichannel": False, "export": True},
    },
    {
        "code": "premium", "name": "Premium", "price_monthly_cents": 9900, "trial_days": 14, "sort_order": 3,
        "description": "Campañas multicanal (email, SMS, WhatsApp), automatizaciones avanzadas y más capacidad.",
        "limits": {"max_customers": 20000, "max_employees": 50, "max_programs": 5, "max_campaigns_month": 60,
                   "max_email_month": 50000, "max_sms_month": 1000, "max_whatsapp_month": 2000, "ai_requests_month": 100},
        "features": {"stamps": True, "points": True, "marketing": True, "segmentation": True,
                     "automations": True, "advanced_automations": True, "advanced_stats": True,
                     "multichannel": True, "export": True},
    },
]

ADVANCED_TRIGGERS = {"birthday", "inactive_days"}
CHANNEL_METRIC = {"email": "max_email_month", "sms": "max_sms_month", "whatsapp": "max_whatsapp_month"}
USAGE_METRIC = {"email": "email_sent", "sms": "sms_sent", "whatsapp": "whatsapp_sent"}


def period(dt: datetime | None = None) -> str:
    return (dt or datetime.now(UTC)).strftime("%Y-%m")


def plan_of(db: Session, tenant: Tenant) -> Plan | None:
    return tenant.plan or (db.get(Plan, tenant.plan_id) if tenant.plan_id else None)


def has_feature(db: Session, tenant: Tenant, feature: str) -> bool:
    plan = plan_of(db, tenant)
    return bool(plan and plan.features.get(feature))


def require_feature(db: Session, tenant: Tenant, feature: str, label: str) -> None:
    if not has_feature(db, tenant, feature):
        raise LimitExceeded(f"{label} no está incluido en tu plan. Mejora tu plan para activarlo.", "feature_unavailable",
                            details={"feature": feature})


def limit_of(db: Session, tenant: Tenant, key: str) -> int | None:
    plan = plan_of(db, tenant)
    if not plan:
        return 0
    value = plan.limits.get(key)
    return None if value is None else int(value)


def current_usage(db: Session, tenant_id: uuid.UUID, metric: str, per: str | None = None) -> int:
    return db.scalar(
        select(UsageCounter.quantity).where(
            UsageCounter.tenant_id == tenant_id, UsageCounter.period == (per or period()), UsageCounter.metric == metric
        )
    ) or 0


def live_count(db: Session, tenant_id: uuid.UUID, key: str) -> int:
    if key == "max_customers":
        q = select(func.count()).select_from(Customer).where(
            Customer.tenant_id == tenant_id, Customer.status != CustomerStatus.erased
        )
    elif key == "max_employees":
        q = select(func.count()).select_from(Employee).where(
            Employee.tenant_id == tenant_id, Employee.status != EmployeeStatus.disabled
        )
    elif key == "max_programs":
        q = select(func.count()).select_from(LoyaltyProgram).where(LoyaltyProgram.tenant_id == tenant_id)
    else:
        raise ValueError(key)
    return db.scalar(q) or 0


LIVE_LABELS = {"max_customers": "clientes", "max_employees": "empleados", "max_programs": "programas"}


def check_live_limit(db: Session, tenant: Tenant, key: str, adding: int = 1) -> None:
    limit = limit_of(db, tenant, key)
    if limit is None:
        return
    used = live_count(db, tenant.id, key)
    if used + adding > limit:
        raise LimitExceeded(
            f"Has alcanzado el límite de {limit} {LIVE_LABELS[key]} de tu plan.",
            details={"limit": key, "max": limit, "used": used},
        )


def remaining_monthly(db: Session, tenant: Tenant, limit_key: str, metric: str) -> int | None:
    limit = limit_of(db, tenant, limit_key)
    if limit is None:
        return None
    return max(0, limit - current_usage(db, tenant.id, metric))


def record_usage(db: Session, tenant_id: uuid.UUID, metric: str, quantity: int = 1, cost_micros: int = 0) -> None:
    """Atomic upsert of the monthly counter."""
    stmt = insert(UsageCounter).values(
        id=uuid.uuid4(), tenant_id=tenant_id, period=period(), metric=metric, quantity=quantity, cost_micros=cost_micros
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_usage_period_metric",
        set_={
            "quantity": UsageCounter.quantity + stmt.excluded.quantity,
            "cost_micros": UsageCounter.cost_micros + stmt.excluded.cost_micros,
            "updated_at": func.now(),
        },
    )
    db.execute(stmt)


def seed_plans(db: Session) -> None:
    for p in DEFAULT_PLANS:
        if not db.scalar(select(Plan).where(Plan.code == p["code"])):
            db.add(Plan(**p))
