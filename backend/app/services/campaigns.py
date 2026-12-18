"""Marketing campaigns: templates, audience snapshot, throttled batch sending with retries."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError, LimitExceeded
from app.models import Business, Campaign, CampaignRecipient, CampaignStatus, Customer, Segment, Tenant
from app.services import plans
from app.services.messaging.dispatch import address_for, eligibility, send_to_customer
from app.services.segments import customer_query

TEMPLATES = {
    "exclusive_offer": {"name": "Oferta exclusiva", "subject": "Una oferta solo para ti, {nombre}",
                        "body": "¡Hola, {nombre}! Por ser cliente de {negocio} tienes {descuento} de descuento esta semana."},
    "new_promotion": {"name": "Nueva promoción", "subject": "Nueva promoción en {negocio}",
                      "body": "¡Hola, {nombre}! Tenemos una nueva promoción en {negocio}: {descuento}. ¡Te esperamos!"},
    "news": {"name": "Novedad del establecimiento", "subject": "Novedades en {negocio}",
             "body": "¡Hola, {nombre}! Queremos contarte una novedad de {negocio}. Ven a conocerla."},
    "winback": {"name": "Recuperación de clientes", "subject": "Te echamos de menos, {nombre}",
                "body": "¡Hola, {nombre}! Hace tiempo que no nos visitas. Esta semana tienes un {descuento} de descuento en tu próximo servicio."},
    "birthday": {"name": "Felicitación de cumpleaños", "subject": "¡Feliz cumpleaños, {nombre}!",
                 "body": "¡Feliz cumpleaños, {nombre}! En {negocio} te regalamos {recompensa}. Te esperamos."},
    "reward_ready": {"name": "Recompensa conseguida", "subject": "🎁 Tu recompensa te espera",
                     "body": "¡Enhorabuena, {nombre}! Has conseguido {recompensa} en {negocio}. Enséñanos tu tarjeta para canjearla."},
    "visit_reminder": {"name": "Recordatorio de visita", "subject": "¿Nos vemos pronto?",
                       "body": "¡Hola, {nombre}! Tu última visita a {negocio} fue el {ultima_visita}. Estás más cerca de tu recompensa."},
    "seasonal": {"name": "Promoción de temporada", "subject": "Promoción de temporada en {negocio}",
                 "body": "¡Hola, {nombre}! Llega nuestra promoción de temporada: {descuento}. Solo hasta fin de mes."},
    "welcome": {"name": "Bienvenida", "subject": "Bienvenido/a a {negocio}",
                "body": "¡Hola, {nombre}! Gracias por unirte al programa de {negocio}. Cada visita suma para tu próxima recompensa."},
}

BATCH_SIZE = 100
MAX_ATTEMPTS = 3


def check_can_send(db: Session, tenant: Tenant, channel: str) -> None:
    plans.require_feature(db, tenant, "marketing", "El marketing")
    if channel in ("sms", "whatsapp"):
        plans.require_feature(db, tenant, "multichannel", "Las campañas por SMS/WhatsApp")
    limit = plans.limit_of(db, tenant, "max_campaigns_month")
    if limit is not None and plans.current_usage(db, tenant.id, "campaigns") >= limit:
        raise LimitExceeded(f"Has alcanzado el máximo de {limit} campañas este mes.")


def audience_rules(db: Session, c: Campaign) -> dict:
    if c.segment_id:
        seg = db.get(Segment, c.segment_id)
        if not seg:
            raise AppError("El segmento ya no existe", "segment_missing", 422)
        return seg.rules
    return c.audience or {"filter": "all"}


def preview_audience(db: Session, business_id: uuid.UUID, channel: str, rules: dict) -> dict:
    customers = db.scalars(customer_query(business_id, rules)).all()
    counts: dict[str, int] = {"total": len(customers), "eligible": 0}
    for cu in customers:
        skip = eligibility(db, cu, channel)
        key = skip.status if skip else "eligible"
        counts[key] = counts.get(key, 0) + 1
    return counts


def launch(db: Session, tenant: Tenant, c: Campaign) -> None:
    """Snapshot recipients (so later registrations don't change who receives it) and start sending."""
    if c.status not in (CampaignStatus.draft, CampaignStatus.scheduled):
        raise AppError("Esta campaña ya se ha enviado o cancelado", "campaign_state", 409)
    check_can_send(db, tenant, c.channel)
    if c.channel == "whatsapp" and not (c.whatsapp_template or {}).get("name"):
        raise AppError("Para WhatsApp indica el nombre de la plantilla aprobada por Meta", "whatsapp_template_required", 422)
    rules = audience_rules(db, c)
    customers = db.scalars(customer_query(c.business_id, rules)).all()
    for cu in customers:
        skip = eligibility(db, cu, c.channel)
        db.add(CampaignRecipient(tenant_id=c.tenant_id, campaign_id=c.id, customer_id=cu.id,
                                 address=address_for(cu, c.channel), status=skip.status if skip else "pending",
                                 error=skip.error if skip else None))
    c.status = CampaignStatus.sending
    c.started_at = datetime.now(UTC)
    c.stats = {"total": len(customers)}
    plans.record_usage(db, tenant.id, "campaigns", 1)
    db.flush()


def send_batch(db: Session, campaign_id: uuid.UUID) -> int:
    """Send up to BATCH_SIZE pending recipients. Returns how many were processed (0 = done)."""
    c = db.get(Campaign, campaign_id)
    if not c or c.status != CampaignStatus.sending:
        return 0
    tenant, business = db.get(Tenant, c.tenant_id), db.get(Business, c.business_id)
    rows = db.scalars(
        select(CampaignRecipient)
        .where(CampaignRecipient.campaign_id == c.id, CampaignRecipient.status == "pending")
        .limit(BATCH_SIZE).with_for_update(skip_locked=True)
    ).all()
    for r in rows:
        customer = db.get(Customer, r.customer_id)
        r.attempts += 1
        d = send_to_customer(db, tenant, business, customer, c.channel, subject=c.subject, body=c.body,
                             kind="campaign", variables=c.variables, campaign_id=c.id,
                             whatsapp_template=c.whatsapp_template)
        if d.status == "failed" and not d.permanent and r.attempts < MAX_ATTEMPTS:
            r.error = d.error  # stays pending → retried in the next batch
            continue
        r.status, r.error, r.provider_message_id = d.status, d.error, d.provider_message_id
        if d.status == "sent":
            r.sent_at = datetime.now(UTC)
    db.flush()
    if not rows:
        finish(db, c)
    return len(rows)


def finish(db: Session, c: Campaign) -> None:
    counts = dict(db.execute(select(CampaignRecipient.status, func.count())
                             .where(CampaignRecipient.campaign_id == c.id).group_by(CampaignRecipient.status)).all())
    c.stats = {"total": sum(counts.values()), **counts}
    c.finished_at = datetime.now(UTC)
    c.status = CampaignStatus.sent if counts.get("sent") or not counts.get("failed") else CampaignStatus.failed
    if c.status == CampaignStatus.failed:
        c.error = "Ningún mensaje pudo enviarse. Revisa la configuración del canal."


def cancel(db: Session, c: Campaign) -> None:
    if c.status not in (CampaignStatus.draft, CampaignStatus.scheduled, CampaignStatus.sending):
        raise AppError("No se puede cancelar en este estado", "campaign_state", 409)
    db.execute(update(CampaignRecipient).where(CampaignRecipient.campaign_id == c.id,
                                               CampaignRecipient.status == "pending").values(status="cancelled"))
    c.status = CampaignStatus.cancelled
    c.finished_at = datetime.now(UTC)
