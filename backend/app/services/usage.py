"""Consumption alerts and profitability (cost per tenant vs. subscription revenue)."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import (
    Customer,
    CustomerStatus,
    InfraCost,
    LoyaltyCard,
    CardStatus,
    Notification,
    Subscription,
    SubscriptionStatus,
    Tenant,
    TenantStatus,
    UsageCounter,
)
from app.services import plans

ALERT_THRESHOLD = 0.8
LIMITED_METRICS = {"email_sent": "max_email_month", "sms_sent": "max_sms_month",
                   "whatsapp_sent": "max_whatsapp_month", "campaigns": "max_campaigns_month"}


def _notify(db: Session, tenant_id: uuid.UUID | None, audience: str, kind: str, title: str, body: str, key: str) -> bool:
    stmt = insert(Notification).values(id=uuid.uuid4(), tenant_id=tenant_id, audience=audience, kind=kind,
                                       severity="warning", title=title, body=body, dedupe_key=key)
    return db.execute(stmt.on_conflict_do_nothing(index_elements=["dedupe_key"])).rowcount > 0


def check_alerts(db: Session) -> int:
    """Runs with bypass. Creates one notification per tenant/metric/month when usage passes 80% or 100%."""
    created = 0
    per = plans.period()
    for tenant in db.scalars(select(Tenant).where(Tenant.status == TenantStatus.active)):
        for metric, limit_key in LIMITED_METRICS.items():
            limit = plans.limit_of(db, tenant, limit_key)
            if not limit:
                continue
            used = plans.current_usage(db, tenant.id, metric)
            for level in (1.0, ALERT_THRESHOLD):
                if used >= limit * level:
                    pct = int(level * 100)
                    title = f"Consumo de {metric.replace('_', ' ')}: {pct}% del límite"
                    body = f"{used} de {limit} este mes."
                    key = f"usage:{tenant.id}:{per}:{metric}:{pct}"
                    created += _notify(db, tenant.id, "tenant", "usage", title, body, key)
                    created += _notify(db, None, "platform", "usage", f"{tenant.name} · {title}", body, key + ":p")
                    break
    return created


def profitability(db: Session, period: str | None = None) -> dict:
    """Revenue (configured subscription price) minus variable costs (real provider prices × usage)
    minus infrastructure cost split by active cards. Missing prices are reported, not invented."""
    per = period or plans.period()
    infra_cents = db.scalar(select(func.coalesce(func.sum(InfraCost.amount_cents), 0)).where(InfraCost.period == per))
    cards_by_tenant = dict(db.execute(select(LoyaltyCard.tenant_id, func.count()).where(
        LoyaltyCard.status == CardStatus.active).group_by(LoyaltyCard.tenant_id)).all())
    total_cards = sum(cards_by_tenant.values()) or 0
    customers = dict(db.execute(select(Customer.tenant_id, func.count()).where(
        Customer.status != CustomerStatus.erased).group_by(Customer.tenant_id)).all())
    usage = {}
    for tid, metric, qty, cost in db.execute(select(UsageCounter.tenant_id, UsageCounter.metric, UsageCounter.quantity,
                                                    UsageCounter.cost_micros).where(UsageCounter.period == per)):
        usage.setdefault(tid, {})[metric] = {"quantity": qty, "cost_cents": round(cost / 10_000, 2)}
    rows = []
    for t in db.scalars(select(Tenant).where(Tenant.status != TenantStatus.deleted)):
        sub = db.scalar(select(Subscription).where(Subscription.tenant_id == t.id)
                        .order_by(Subscription.created_at.desc()).limit(1))
        paying = sub and sub.status in (SubscriptionStatus.active, SubscriptionStatus.manual)
        revenue = sub.price_monthly_cents if paying else 0
        variable = sum(m["cost_cents"] for m in usage.get(t.id, {}).values())
        cards = cards_by_tenant.get(t.id, 0)
        infra_share = round(infra_cents * cards / total_cards, 2) if total_cards else 0
        cost = round(variable + infra_share, 2)
        rows.append({
            "tenant_id": t.id, "name": t.name, "plan": t.plan.code if t.plan else None,
            "subscription_status": sub.status.value if sub else None, "revenue_cents": revenue,
            "variable_cost_cents": variable, "infra_share_cents": infra_share, "total_cost_cents": cost,
            "margin_cents": round(revenue - cost, 2), "active_cards": cards, "customers": customers.get(t.id, 0),
            "cost_per_card_cents": round(cost / cards, 2) if cards else None,
            "usage": usage.get(t.id, {}),
        })
    revenue_total = sum(r["revenue_cents"] for r in rows)
    cost_total = sum(r["total_cost_cents"] for r in rows)
    return {"period": per, "infra_cost_cents": infra_cents, "revenue_cents": revenue_total,
            "cost_cents": round(cost_total, 2), "margin_cents": round(revenue_total - cost_total, 2),
            "active_cards": total_cards,
            "cost_per_card_cents": round(cost_total / total_cards, 2) if total_cards else None,
            "tenants": sorted(rows, key=lambda r: r["margin_cents"])}
