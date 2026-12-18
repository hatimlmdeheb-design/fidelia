"""Customer filters shared by the CRM, segments and campaigns (one implementation, no duplication)."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, and_, exists, extract, func, or_, select

from app.core.errors import AppError
from app.models import CardStatus, Customer, CustomerStatus, LoyaltyCard, RedemptionStatus, RewardRedemption

PRESETS = {
    "all": "Todos",
    "new": "Nuevos (últimos 30 días)",
    "active": "Activos (visita en 30 días)",
    "inactive": "Inactivos (sin visita en 30 días)",
    "inactive_30": "30 días sin visitar",
    "inactive_60": "60 días sin visitar",
    "inactive_90": "90 días sin visitar",
    "frequent": "Frecuentes (5+ visitas)",
    "with_rewards": "Con recompensas pendientes",
    "expiring": "Tarjeta caduca en 30 días",
    "birthday_month": "Cumpleaños este mes",
    "never_visited": "Registrados sin visitas",
}

FIELDS = {"visits_count": Customer.visits_count, "created_at": Customer.created_at,
          "last_visit_at": Customer.last_visit_at}
OPS = {"gte": lambda c, v: c >= v, "lte": lambda c, v: c <= v, "eq": lambda c, v: c == v}


def preset_condition(name: str):
    now = datetime.now(UTC)
    last_activity = func.coalesce(Customer.last_visit_at, Customer.created_at)
    if name == "all":
        return None
    if name == "new":
        return Customer.created_at >= now - timedelta(days=30)
    if name == "active":
        return Customer.last_visit_at >= now - timedelta(days=30)
    if name == "inactive":
        return last_activity < now - timedelta(days=30)
    if name.startswith("inactive_"):
        days = int(name.split("_")[1])
        return last_activity < now - timedelta(days=days)
    if name == "frequent":
        return Customer.visits_count >= 5
    if name == "never_visited":
        return Customer.visits_count == 0
    if name == "with_rewards":
        return exists().where(RewardRedemption.customer_id == Customer.id,
                              RewardRedemption.status == RedemptionStatus.available)
    if name == "expiring":
        return exists().where(LoyaltyCard.customer_id == Customer.id, LoyaltyCard.status == CardStatus.active,
                              LoyaltyCard.expires_at.is_not(None),
                              LoyaltyCard.expires_at <= now + timedelta(days=30))
    if name == "birthday_month":
        return extract("month", Customer.birthdate) == now.month
    raise AppError(f"Filtro desconocido: {name}", "unknown_filter", 422)


def customer_query(business_id: uuid.UUID, rules: dict | None = None, search: str | None = None) -> Select:
    """rules: {"filter": "inactive_30"} and/or {"all": [{"field": "visits_count", "op": "gte", "value": 3}],
    "consent": "email"}"""
    rules = rules or {}
    stmt = select(Customer).where(Customer.business_id == business_id, Customer.status == CustomerStatus.active)
    conds = []
    if rules.get("filter"):
        c = preset_condition(rules["filter"])
        if c is not None:
            conds.append(c)
    for cond in rules.get("all", []):
        field, op = FIELDS.get(cond.get("field")), OPS.get(cond.get("op"))
        if field is None or op is None:
            raise AppError("Condición de segmento inválida", "invalid_segment", 422)
        conds.append(op(field, cond.get("value")))
    if rules.get("consent") in ("email", "sms", "whatsapp"):
        conds.append(getattr(Customer, f"consent_{rules['consent']}").is_(True))
    if search:
        like = f"%{search.strip()}%"
        conds.append(or_(Customer.name.ilike(like), Customer.email.ilike(like), Customer.phone_e164.ilike(like)))
    if conds:
        stmt = stmt.where(and_(*conds))
    return stmt
