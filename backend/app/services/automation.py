"""Automation engine: trigger → actions, with per-event deduplication and execution log.

Safety: actions that touch balances go through the loyalty engine (same rules, ledger,
idempotency). Messages go through the consent/quota/budget dispatcher.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, extract, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.db import set_rls
from app.core.errors import AppError
from app.models import (
    AutomationExecution,
    AutomationRule,
    Business,
    Customer,
    CustomerStatus,
    LoyaltyCard,
    CardStatus,
    LoyaltyTransaction,
    RewardRedemption,
    Tenant,
    TenantStatus,
    TxType,
)
from app.services import loyalty_engine as engine
from app.services import plans
from app.services.audit import Actor
from app.services.messaging.dispatch import send_to_customer

log = logging.getLogger("app.automation")

EVENT_TRIGGERS = {"customer_registered", "stamp_added", "points_added", "reward_unlocked", "reward_redeemed"}
SCHEDULED_TRIGGERS = {"inactive_days", "birthday"}
TRIGGERS = EVENT_TRIGGERS | SCHEDULED_TRIGGERS
ACTION_TYPES = {"send_message", "add_stamps", "add_points", "grant_reward", "add_tag"}

# Recommended rules offered (inactive) to every new business.
RECOMMENDED = [
    {"name": "Bienvenida", "trigger": "customer_registered", "actions": [
        {"type": "send_message", "channel": "email", "template_key": "welcome"}]},
    {"name": "Aviso de recompensa conseguida", "trigger": "reward_unlocked", "actions": [
        {"type": "send_message", "channel": "email", "template_key": "reward_ready"}]},
    {"name": "Recuperar clientes inactivos (30 días)", "trigger": "inactive_days", "trigger_config": {"days": 30},
     "actions": [{"type": "add_tag", "tag": "inactivo_30"},
                 {"type": "send_message", "channel": "email", "template_key": "winback",
                  "variables": {"descuento": "10%"}}]},
    {"name": "Felicitación de cumpleaños", "trigger": "birthday", "actions": [
        {"type": "send_message", "channel": "email", "template_key": "birthday",
         "variables": {"recompensa": "un detalle especial"}}]},
]


def validate_rule(trigger: str, actions: list[dict], trigger_config: dict) -> None:
    if trigger not in TRIGGERS:
        raise AppError("Disparador no válido", "invalid_trigger", 422)
    if not actions:
        raise AppError("Añade al menos una acción", "no_actions", 422)
    for a in actions:
        t = a.get("type")
        if t not in ACTION_TYPES:
            raise AppError(f"Acción no válida: {t}", "invalid_action", 422)
        if t == "send_message":
            if a.get("channel") not in ("email", "sms", "whatsapp"):
                raise AppError("Canal no válido", "invalid_channel", 422)
            if not a.get("template_key") and not a.get("body"):
                raise AppError("El mensaje necesita una plantilla o un texto", "invalid_action", 422)
        if t in ("add_stamps", "add_points") and not (1 <= int(a.get("amount", 0)) <= 50):
            raise AppError("La cantidad debe estar entre 1 y 50", "invalid_action", 422)
    if trigger == "inactive_days" and not (7 <= int(trigger_config.get("days", 0)) <= 365):
        raise AppError("Los días de inactividad deben estar entre 7 y 365", "invalid_trigger", 422)


def check_plan(db: Session, tenant: Tenant, trigger: str) -> None:
    plans.require_feature(db, tenant, "automations", "Las automatizaciones")
    if trigger in plans.ADVANCED_TRIGGERS:
        plans.require_feature(db, tenant, "advanced_automations", "Las automatizaciones avanzadas")


def _claim(db: Session, rule: AutomationRule, customer_id: uuid.UUID | None, dedupe_key: str) -> AutomationExecution | None:
    """Insert the execution row; the unique (rule_id, dedupe_key) makes a rule run once per event."""
    stmt = (insert(AutomationExecution)
            .values(id=uuid.uuid4(), tenant_id=rule.tenant_id, rule_id=rule.id, customer_id=customer_id,
                    dedupe_key=dedupe_key, status="running", attempts=1)
            .on_conflict_do_nothing(constraint="uq_automation_dedupe")
            .returning(AutomationExecution.id))
    new_id = db.execute(stmt).scalar()
    return db.get(AutomationExecution, new_id) if new_id else None


def _over_customer_cap(db: Session, rule: AutomationRule, customer_id: uuid.UUID) -> bool:
    if not rule.max_per_customer:
        return False
    done = db.scalar(select(func.count()).select_from(AutomationExecution).where(
        AutomationExecution.rule_id == rule.id, AutomationExecution.customer_id == customer_id,
        AutomationExecution.status == "done"))
    return done >= rule.max_per_customer


def run_rule(db: Session, rule: AutomationRule, customer: Customer, dedupe_key: str, context: dict | None = None) -> str:
    tenant = db.get(Tenant, rule.tenant_id)
    try:
        check_plan(db, tenant, rule.trigger)
    except AppError:
        return "skipped_plan"
    if _over_customer_cap(db, rule, customer.id):
        return "skipped_cap"
    ex = _claim(db, rule, customer.id, dedupe_key)
    if not ex:
        return "duplicate"
    business = db.get(Business, rule.business_id)
    results, error = [], None
    try:
        with db.begin_nested():
            for i, action in enumerate(rule.actions):
                results.append(_execute(db, tenant, business, customer, action, ex, i, context or {}))
        ex.status = "done"
    except Exception as exc:  # recorded, never hidden
        log.exception("automation failed", extra={"rule": str(rule.id)})
        error = str(exc)[:500]
        ex.status = "failed"
    ex.result = {"actions": results}
    ex.error = error
    ex.finished_at = datetime.now(UTC)
    db.flush()
    return ex.status


def _execute(db: Session, tenant: Tenant, business: Business, customer: Customer, action: dict,
             ex: AutomationExecution, index: int, context: dict) -> dict:
    from app.services.campaigns import TEMPLATES

    t = action["type"]
    actor = Actor.system("automation")
    if t == "send_message":
        tpl = TEMPLATES.get(action.get("template_key") or "", {})
        d = send_to_customer(db, tenant, business, customer, action["channel"],
                             subject=action.get("subject") or tpl.get("subject"),
                             body=action.get("body") or tpl.get("body", ""), kind="automation",
                             variables={**context, **(action.get("variables") or {})},
                             automation_execution_id=ex.id, whatsapp_template=action.get("whatsapp_template"))
        return {"type": t, "status": d.status, "error": d.error}
    card = db.scalar(select(LoyaltyCard).where(LoyaltyCard.customer_id == customer.id,
                                               LoyaltyCard.status == CardStatus.active)
                     .order_by(LoyaltyCard.created_at).limit(1))
    if t in ("add_stamps", "add_points", "grant_reward") and not card:
        return {"type": t, "status": "skipped", "error": "Sin tarjeta activa"}
    key = f"auto-{ex.id.hex[:24]}-{index}"
    if t == "add_stamps":
        r = engine.add_stamps(db, card.id, actor, quantity=int(action["amount"]), idempotency_key=key,
                              reason=f"Automatización: {action.get('reason') or 'regalo'}")
        _emit(db, r.events)
        return {"type": t, "status": "done"}
    if t == "add_points":
        r = engine.add_points(db, card.id, actor, points=int(action["amount"]), idempotency_key=key,
                              reason="Automatización")
        _emit(db, r.events)
        return {"type": t, "status": "done"}
    if t == "grant_reward":
        locked = engine._lock_card(db, card.id)
        program = locked.program
        reward = next((r for r in program.rewards if str(r.id) == str(action.get("reward_id"))), None)
        red = engine._new_redemption(db, locked, program, reward, "automation")
        if action.get("reward_name") and not reward:
            red.reward_name = action["reward_name"][:120]
        engine._ledger(db, locked, TxType.reward_unlocked, actor, redemption=red, key=key,
                       reason=f"Regalo automático: {red.reward_name}")
        return {"type": t, "status": "done", "redemption_id": str(red.id)}
    if t == "add_tag":
        tag = str(action.get("tag", ""))[:40]
        if tag and tag not in (customer.tags or []):
            customer.tags = [*(customer.tags or []), tag]
        return {"type": t, "status": "done"}
    raise AppError(f"Acción desconocida {t}")


def _emit(db: Session, evs: list[dict]) -> None:
    from app.services import events

    # stamp events produced by automations update wallets but must not re-trigger automations
    events.emit(db, [{**e, "origin": "automation"} for e in evs])


# ---------------------------------------------------------------- event-driven
def handle_event(db: Session, event: dict, event_id: int) -> dict:
    """Called by the worker with RLS pinned to the event's tenant."""
    etype = event.get("type")
    if etype not in EVENT_TRIGGERS or event.get("origin") == "automation":
        return {"skipped": True}
    tenant = db.get(Tenant, uuid.UUID(event["tenant_id"]))
    if not tenant or tenant.status != TenantStatus.active:
        return {"skipped": "tenant_inactive"}
    rules = db.scalars(select(AutomationRule).where(
        AutomationRule.business_id == uuid.UUID(event["business_id"]), AutomationRule.trigger == etype,
        AutomationRule.is_active.is_(True))).all()
    customer = db.get(Customer, uuid.UUID(event["customer_id"])) if event.get("customer_id") else None
    if not customer or customer.status != CustomerStatus.active:
        return {"skipped": "no_customer"}
    context = {}
    if etype == "reward_unlocked" and event.get("redemption_id"):
        red = db.get(RewardRedemption, uuid.UUID(event["redemption_id"]))
        context["recompensa"] = red.reward_name if red else ""
    out = {}
    for rule in rules:
        out[str(rule.id)] = run_rule(db, rule, customer, f"event:{event_id}", context)
    return out


# ---------------------------------------------------------------- scheduled (daily)
def run_daily_for_tenant(db: Session, tenant_id: uuid.UUID, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    set_rls(db, tenant_id=tenant_id)
    rules = db.scalars(select(AutomationRule).where(AutomationRule.trigger.in_(SCHEDULED_TRIGGERS),
                                                    AutomationRule.is_active.is_(True))).all()
    stats = {}
    for rule in rules:
        business = db.get(Business, rule.business_id)
        local_today = now.astimezone(ZoneInfo(business.timezone)).date()
        if rule.trigger == "inactive_days":
            days = int(rule.trigger_config.get("days", 30))
            last = func.coalesce(Customer.last_visit_at, Customer.created_at)
            # customers who crossed the threshold in the last 7 days (catch-up if the job missed days)
            q = select(Customer).where(Customer.business_id == business.id, Customer.status == CustomerStatus.active,
                                       last < now - timedelta(days=days), last >= now - timedelta(days=days + 7))
            for cu in db.scalars(q):
                anchor = (cu.last_visit_at or cu.created_at).date().isoformat()
                stats[f"{rule.id}:{cu.id}"] = run_rule(db, rule, cu, f"inactive:{days}:{anchor}")
        elif rule.trigger == "birthday":
            q = select(Customer).where(Customer.business_id == business.id, Customer.status == CustomerStatus.active,
                                       and_(extract("month", Customer.birthdate) == local_today.month,
                                            extract("day", Customer.birthdate) == local_today.day))
            for cu in db.scalars(q):
                stats[f"{rule.id}:{cu.id}"] = run_rule(db, rule, cu, f"birthday:{local_today.year}")
    return stats


def install_recommended(db: Session, tenant_id: uuid.UUID, business_id: uuid.UUID) -> None:
    for r in RECOMMENDED:
        db.add(AutomationRule(tenant_id=tenant_id, business_id=business_id, name=r["name"], trigger=r["trigger"],
                              trigger_config=r.get("trigger_config", {}), actions=r["actions"], is_active=False))
