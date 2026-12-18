"""Single entry point to message a customer: consent, exclusion list, plan quota, budget,
cost accounting and communication log. Used by campaigns and automations alike."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Business, CommunicationLog, Customer, CustomerStatus, ProviderPrice, Tenant, UsageCounter
from app.services import plans
from app.services.customers import is_suppressed
from app.services.links import unsubscribe_url
from app.services.messaging.providers import NotConfigured, OutboundMessage, SendError, get_provider

VARIABLES = ("nombre", "negocio", "recompensa", "descuento", "fecha", "ultima_visita")
_VAR = re.compile(r"\{(\w+)\}")


def render(template: str, values: dict[str, str]) -> str:
    """Replace only whitelisted {variables}; unknown placeholders are left untouched."""
    return _VAR.sub(lambda m: str(values.get(m.group(1), m.group(0))) if m.group(1) in VARIABLES else m.group(0),
                    template or "")


def customer_variables(customer: Customer, business: Business, extra: dict | None = None) -> dict[str, str]:
    values = {
        "nombre": (customer.name or "").split(" ")[0] or "cliente",
        "negocio": business.name,
        "fecha": datetime.now(UTC).strftime("%d/%m/%Y"),
        "ultima_visita": customer.last_visit_at.strftime("%d/%m/%Y") if customer.last_visit_at else "—",
    }
    values.update({k: str(v) for k, v in (extra or {}).items() if k in VARIABLES})
    return values


def address_for(customer: Customer, channel: str) -> str | None:
    return customer.email if channel == "email" else customer.phone_e164


def unit_cost_micros(db: Session, channel: str, country: str) -> int:
    metric = plans.USAGE_METRIC[channel]
    price = db.scalar(
        select(ProviderPrice.unit_cost_micros)
        .where(ProviderPrice.metric == metric, ProviderPrice.country.in_([country, "*"]),
               ProviderPrice.effective_from <= func.now())
        .order_by((ProviderPrice.country == country).desc(), ProviderPrice.effective_from.desc())
        .limit(1)
    )
    return price or 0  # 0 = price not configured (shown as "sin precio" in the cost panel, never invented)


def month_messaging_cost(db: Session, tenant_id: uuid.UUID) -> int:
    return db.scalar(select(func.coalesce(func.sum(UsageCounter.cost_micros), 0)).where(
        UsageCounter.tenant_id == tenant_id, UsageCounter.period == plans.period(),
        UsageCounter.metric.in_(list(plans.USAGE_METRIC.values())))) or 0


@dataclass
class Delivery:
    status: str  # sent | failed | skipped_no_consent | skipped_suppressed | skipped_no_address | skipped_limit | skipped_budget
    error: str | None = None
    provider_message_id: str | None = None
    permanent: bool = True


def eligibility(db: Session, customer: Customer, channel: str) -> Delivery | None:
    """Return a skip reason, or None when the customer can receive marketing on this channel."""
    if customer.status != CustomerStatus.active:
        return Delivery("skipped_no_consent", "Cliente no activo")
    address = address_for(customer, channel)
    if not address:
        return Delivery("skipped_no_address", f"Sin {('email' if channel == 'email' else 'teléfono')}")
    if not getattr(customer, f"consent_{channel}", False):
        return Delivery("skipped_no_consent", "Sin consentimiento para este canal")
    if is_suppressed(db, customer.tenant_id, channel, address):
        return Delivery("skipped_suppressed", "En lista de exclusión")
    return None


def send_to_customer(db: Session, tenant: Tenant, business: Business, customer: Customer, channel: str, *,
                     subject: str | None, body: str, kind: str, variables: dict | None = None,
                     campaign_id: uuid.UUID | None = None, automation_execution_id: uuid.UUID | None = None,
                     whatsapp_template: dict | None = None) -> Delivery:
    skip = eligibility(db, customer, channel)
    if skip:
        return skip
    limit_key, metric = plans.CHANNEL_METRIC[channel], plans.USAGE_METRIC[channel]
    remaining = plans.remaining_monthly(db, tenant, limit_key, metric)
    if remaining is not None and remaining <= 0:
        return Delivery("skipped_limit", "Límite mensual del plan alcanzado para este canal")
    cost = unit_cost_micros(db, channel, business.country)
    if tenant.messaging_budget_cents is not None and cost:
        if month_messaging_cost(db, tenant.id) + cost > tenant.messaging_budget_cents * 10_000:
            return Delivery("skipped_budget", "Presupuesto mensual de mensajería agotado")


    values = customer_variables(customer, business, variables)
    text = render(body, values)
    unsub = unsubscribe_url(customer.id, channel)
    msg = OutboundMessage(to=address_for(customer, channel), body=text, subject=render(subject or business.name, values),
                          from_name=business.name)
    if channel == "email":
        msg.body = f"{text}\n\n—\nPara dejar de recibir estos emails: {unsub}"
        msg.headers = {"List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    elif channel == "sms":
        msg.body = f"{text} Baja: {unsub}"
    elif channel == "whatsapp":
        if whatsapp_template:
            params = [render(p, values) for p in whatsapp_template.get("parameters", [])]
            msg.whatsapp_template = {**whatsapp_template, "parameters": params}

    log = CommunicationLog(tenant_id=tenant.id, business_id=business.id, customer_id=customer.id, channel=channel,
                           kind=kind, campaign_id=campaign_id, automation_execution_id=automation_execution_id,
                           provider=get_provider(channel).name, status="failed")
    db.add(log)
    try:
        result = get_provider(channel).send(msg)
    except NotConfigured as exc:
        log.error = str(exc)
        return Delivery("failed", str(exc), permanent=True)
    except SendError as exc:
        log.error = str(exc)
        return Delivery("failed", str(exc), permanent=exc.permanent)
    log.status = "sent"
    log.provider_message_id = result.message_id
    log.cost_micros = cost
    plans.record_usage(db, tenant.id, metric, 1, cost)
    return Delivery("sent", provider_message_id=result.message_id)
