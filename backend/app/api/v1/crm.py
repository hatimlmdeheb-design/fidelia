"""CRM: customers list/filters, profile, consents, export, GDPR rights."""

import csv
import io
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import Ctx, require
from app.core.errors import AppError, NotFound
from app.models import (
    CommunicationConsent,
    CommunicationLog,
    Customer,
    CustomerStatus,
    LoyaltyCard,
    LoyaltyProgram,
    LoyaltyTransaction,
    RewardRedemption,
)
from app.services import events, plans
from app.services import loyalty_engine as engine
from app.services.audit import audit
from app.services.customers import RegistrationInput, erase_customer, export_customer, register_customer, set_consent
from app.services.links import card_url
from app.services.segments import PRESETS, customer_query

router = APIRouter(prefix="/customers", tags=["crm"])


def _row(c: Customer, card: LoyaltyCard | None, rewards: int) -> dict:
    return {"id": c.id, "name": c.name, "email": c.email, "phone": c.phone_e164, "created_at": c.created_at,
            "last_visit_at": c.last_visit_at, "visits_count": c.visits_count, "status": c.status,
            "stamps": card.stamps_balance if card else None, "points": card.points_balance if card else None,
            "card_status": card.status if card else None, "rewards_available": rewards,
            "consents": {"email": c.consent_email, "sms": c.consent_sms, "whatsapp": c.consent_whatsapp},
            "tags": c.tags}


@router.get("/filters")
def filters(ctx: Ctx = Depends(require("customers.view"))):
    return [{"key": k, "label": v} for k, v in PRESETS.items()]


@router.get("")
def list_customers(ctx: Ctx = Depends(require("customers.view")), filter: str = Query("all", max_length=30),
                   q: str | None = Query(None, max_length=100), page: int = Query(1, ge=1),
                   page_size: int = Query(25, ge=1, le=100),
                   sort: str = Query("-created_at", pattern="^-?(created_at|last_visit_at|visits_count|name)$")):
    stmt = customer_query(ctx.business_id, {"filter": filter}, q)
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    col = getattr(Customer, sort.lstrip("-"))
    order = col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last()
    customers = ctx.db.scalars(stmt.order_by(order).offset((page - 1) * page_size).limit(page_size)).all()
    ids = [c.id for c in customers]
    cards = {k.customer_id: k for k in ctx.db.scalars(select(LoyaltyCard).where(LoyaltyCard.customer_id.in_(ids))
                                                     .order_by(LoyaltyCard.created_at))} if ids else {}
    rewards = dict(ctx.db.execute(select(RewardRedemption.customer_id, func.count()).where(
        RewardRedemption.customer_id.in_(ids), RewardRedemption.status == "available")
        .group_by(RewardRedemption.customer_id)).all()) if ids else {}
    return {"items": [_row(c, cards.get(c.id), rewards.get(c.id, 0)) for c in customers], "total": total,
            "page": page, "page_size": page_size}


class CustomerCreate(BaseModel):
    name: str | None = Field(None, max_length=160)
    email: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=40)
    birthdate: date | None = None
    consent_email: bool = False
    consent_sms: bool = False
    consent_whatsapp: bool = False
    terms_confirmed: bool = Field(description="El empleado confirma que el cliente aceptó las condiciones")


@router.post("", status_code=201)
def create_customer(body: CustomerCreate, ctx: Ctx = Depends(require("customers.manage"))):
    """In-store registration by staff (the customer gives consent verbally / on a tablet)."""
    program = ctx.db.scalar(select(LoyaltyProgram).where(LoyaltyProgram.business_id == ctx.business_id,
                                                         LoyaltyProgram.is_active.is_(True))
                            .order_by(LoyaltyProgram.created_at).limit(1))
    if not program:
        raise AppError("Activa un programa de fidelización primero", "program_inactive", 422)
    result = register_customer(ctx.db, ctx.business, program, RegistrationInput(
        name=body.name, email=body.email, phone=body.phone, birthdate=body.birthdate,
        accept_terms=body.terms_confirmed,
        consents={"email": body.consent_email, "sms": body.consent_sms, "whatsapp": body.consent_whatsapp},
    ), ctx.actor("manual"), source="staff")
    events.emit(ctx.db, result.events)
    ctx.db.commit()
    events.kick()
    return {"id": result.customer.id, "created": result.created, "card_id": result.card.id,
            "card_url": card_url(result.card.serial)}


def _customer(ctx: Ctx, customer_id: uuid.UUID) -> Customer:
    c = ctx.db.get(Customer, customer_id)
    if not c or c.business_id != ctx.business_id:
        raise NotFound("Cliente no encontrado")
    return c


@router.get("/{customer_id}")
def customer_detail(customer_id: uuid.UUID, ctx: Ctx = Depends(require("customers.view"))):
    c = _customer(ctx, customer_id)
    cards = ctx.db.scalars(select(LoyaltyCard).where(LoyaltyCard.customer_id == c.id)).all()
    txs = ctx.db.scalars(select(LoyaltyTransaction).where(LoyaltyTransaction.customer_id == c.id)
                         .order_by(LoyaltyTransaction.created_at.desc()).limit(100)).all()
    consents = ctx.db.scalars(select(CommunicationConsent).where(CommunicationConsent.customer_id == c.id)
                              .order_by(CommunicationConsent.created_at.desc())).all()
    comms = ctx.db.scalars(select(CommunicationLog).where(CommunicationLog.customer_id == c.id)
                           .order_by(CommunicationLog.created_at.desc()).limit(50)).all()
    return {
        "customer": {"id": c.id, "name": c.name, "email": c.email, "phone": c.phone_e164, "birthdate": c.birthdate,
                     "created_at": c.created_at, "last_visit_at": c.last_visit_at, "visits_count": c.visits_count,
                     "status": c.status, "source": c.source, "notes": c.notes, "tags": c.tags,
                     "terms_accepted_at": c.terms_accepted_at, "terms_version": c.terms_version,
                     "consents": {"email": c.consent_email, "sms": c.consent_sms, "whatsapp": c.consent_whatsapp}},
        "cards": [{**engine.card_summary(ctx.db, k), "card_url": card_url(k.serial)} for k in cards],
        "transactions": [{"id": t.id, "type": t.type.value, "stamps_delta": t.stamps_delta,
                          "points_delta": t.points_delta, "stamps_after": t.stamps_after,
                          "points_after": t.points_after, "reason": t.reason, "source": t.source,
                          "reverses_id": t.reverses_id, "created_at": t.created_at} for t in txs],
        "consent_history": [{"channel": x.channel, "purpose": x.purpose, "granted": x.granted,
                             "version": x.text_version, "text": x.text_snapshot, "source": x.source,
                             "ip": str(x.ip) if x.ip else None, "created_at": x.created_at} for x in consents],
        "communications": [{"channel": m.channel, "kind": m.kind, "status": m.status, "error": m.error,
                            "created_at": m.created_at} for m in comms],
    }


class CustomerUpdate(BaseModel):
    name: str | None = Field(None, max_length=160)
    email: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=40)
    birthdate: date | None = None
    notes: str | None = Field(None, max_length=2000)
    tags: list[str] | None = None
    status: CustomerStatus | None = None


@router.patch("/{customer_id}")
def update_customer(customer_id: uuid.UUID, body: CustomerUpdate, ctx: Ctx = Depends(require("customers.manage"))):
    """Rectification (GDPR art. 16) is done here and audited."""
    from app.services.customers import find_existing, normalize_email, normalize_phone

    c = _customer(ctx, customer_id)
    if c.status == CustomerStatus.erased:
        raise AppError("Cliente suprimido: no se puede editar", "erased", 409)
    changes = body.model_dump(exclude_unset=True)
    if "email" in changes:
        changes["email"] = normalize_email(changes["email"])
    if "phone" in changes:
        changes["phone_e164"] = normalize_phone(changes.pop("phone"), ctx.business.country)
    if body.status == CustomerStatus.erased:
        raise AppError("Usa la acción de supresión para borrar datos", "use_erase", 422)
    dup = find_existing(ctx.db, ctx.business_id, changes.get("email"), changes.get("phone_e164"))
    if dup and dup.id != c.id:
        raise AppError("Ya existe otro cliente con ese email o teléfono", "duplicate", 409)
    for k, v in changes.items():
        setattr(c, k, v)
    if "tags" in changes:
        c.tags = [str(t)[:40] for t in (body.tags or [])][:20]
    audit(ctx.db, "customer.updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="customer", entity_id=c.id,
          data={"fields": sorted(changes)})
    ctx.db.commit()
    return {"ok": True}


class ConsentChange(BaseModel):
    channel: str = Field(pattern="^(email|sms|whatsapp)$")
    granted: bool
    note: str | None = Field(None, max_length=200)


@router.post("/{customer_id}/consents")
def change_consent(customer_id: uuid.UUID, body: ConsentChange, ctx: Ctx = Depends(require("customers.manage"))):
    c = _customer(ctx, customer_id)
    if body.granted and not ctx.has("customers.privacy"):
        # granting marketing consent on behalf of a customer needs elevated permission (proof required)
        raise AppError("Solo el propietario puede registrar un consentimiento en nombre del cliente", "missing_permission", 403)
    changed = set_consent(ctx.db, c, ctx.business, body.channel, body.granted, ctx.actor(), "admin")
    audit(ctx.db, "customer.consent_changed", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="customer",
          entity_id=c.id, data=body.model_dump())
    ctx.db.commit()
    return {"changed": changed}


@router.get("/{customer_id}/export")
def gdpr_export(customer_id: uuid.UUID, ctx: Ctx = Depends(require("customers.privacy"))):
    c = _customer(ctx, customer_id)
    data = export_customer(ctx.db, c)
    audit(ctx.db, "customer.exported", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="customer", entity_id=c.id)
    ctx.db.commit()
    return data


class EraseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)
    confirm: bool


@router.post("/{customer_id}/erase")
def gdpr_erase(customer_id: uuid.UUID, body: EraseIn, ctx: Ctx = Depends(require("customers.privacy"))):
    if not body.confirm:
        raise AppError("Confirma la supresión", "confirmation_required", 422)
    c = _customer(ctx, customer_id)
    erase_customer(ctx.db, c, ctx.actor(), body.reason)
    ctx.db.commit()
    return {"ok": True}


@router.get("/export/csv")
def export_csv(ctx: Ctx = Depends(require("customers.export")), filter: str = Query("all", max_length=30)):
    plans.require_feature(ctx.db, ctx.tenant, "export", "La exportación")
    rows = ctx.db.scalars(customer_query(ctx.business_id, {"filter": filter}).order_by(Customer.created_at)).all()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["nombre", "email", "telefono", "alta", "ultima_visita", "visitas", "consent_email", "consent_sms",
                "consent_whatsapp"])
    for c in rows:
        w.writerow([_safe(c.name), c.email or "", c.phone_e164 or "", c.created_at.date().isoformat(),
                    c.last_visit_at.date().isoformat() if c.last_visit_at else "", c.visits_count,
                    int(c.consent_email), int(c.consent_sms), int(c.consent_whatsapp)])
    audit(ctx.db, "customers.exported_csv", ctx.actor(), tenant_id=ctx.tenant_id, data={"filter": filter,
                                                                                         "rows": len(rows)})
    ctx.db.commit()
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="clientes.csv"'})


def _safe(value: str | None) -> str:
    """Neutralise CSV/formula injection when opened in Excel."""
    v = value or ""
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v
