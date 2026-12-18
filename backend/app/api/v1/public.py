"""Public (unauthenticated) endpoints: registration page, customer card view, unsubscribe.

Each request resolves the business by slug under a short RLS bypass, then pins RLS to that
business' tenant for the rest of the request.
"""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip
from app.core import ratelimit
from app.core.config import settings
from app.core.db import get_db, rls_scope, set_rls
from app.core.errors import AppError, NotFound
from app.core.security import verify_signature
from app.models import Business, BusinessStatus, CardStatus, Customer, LoyaltyCard, LoyaltyProgram, Tenant, TenantStatus
from app.services import events, qr, storage
from app.services.links import card_access_key, card_url
from app.services import loyalty_engine as engine
from app.services.audit import Actor
from app.services.customers import (
    CONSENT_VERSION,
    MARKETING_CHANNELS,
    RegistrationInput,
    consent_text,
    register_customer,
    set_consent,
    terms_text,
)

router = APIRouter(prefix="/public", tags=["public"])


def _business_by_slug(db: Session, slug: str) -> Business:
    with rls_scope(db, bypass=True):
        b = db.scalar(select(Business).where(Business.slug == slug))
        tenant = db.get(Tenant, b.tenant_id) if b else None
    if not b or b.status != BusinessStatus.active or not tenant or tenant.status != TenantStatus.active:
        raise NotFound("Este programa no está disponible", "business_unavailable")
    set_rls(db, tenant_id=b.tenant_id)
    return b


def _active_program(db: Session, business: Business) -> LoyaltyProgram:
    p = db.scalar(select(LoyaltyProgram).where(LoyaltyProgram.business_id == business.id,
                                               LoyaltyProgram.is_active.is_(True))
                  .order_by(LoyaltyProgram.created_at).limit(1))
    if not p:
        raise NotFound("El programa de fidelización no está activo", "program_inactive")
    return p


@router.get("/b/{slug}")
def business_page(slug: str, db: Session = Depends(get_db)):
    b = _business_by_slug(db, slug)
    p = _active_program(db, b)
    return {
        "business": {"name": b.name, "slug": b.slug, "logo_url": storage.public_url(b.logo_path),
                     "primary_color": b.primary_color, "secondary_color": b.secondary_color,
                     "text_color": b.text_color, "city": b.city, "description": b.description,
                     "privacy_policy_url": b.privacy_policy_url, "card_image_url": storage.public_url(b.card_image_path)},
        "program": {"name": p.name, "type": p.type.value, "stamps_required": p.stamps_required,
                    "points_per_visit": p.points_per_visit, "reward_description": p.reward_description,
                    "welcome_stamps": p.welcome_stamps, "welcome_points": p.welcome_points, "terms": p.terms,
                    "rewards": [{"name": r.name, "cost": r.cost} for r in p.rewards if r.is_active]},
        "fields": b.registration_fields or {},
        "consents": {ch: consent_text(ch, b.name) for ch in MARKETING_CHANNELS},
        "terms_text": terms_text(b.name),
        "consent_version": CONSENT_VERSION,
    }


class RegisterIn(BaseModel):
    name: str | None = Field(None, max_length=160)
    email: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=40)
    birthdate: date | None = None
    accept_terms: bool
    consent_email: bool = False
    consent_sms: bool = False
    consent_whatsapp: bool = False
    website: str | None = Field(None, max_length=200)  # honeypot: must stay empty


@router.post("/b/{slug}/register", status_code=201)
def register(slug: str, body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    ratelimit.hit(f"register:{slug}:{ip}", settings.RATE_LIMIT_PUBLIC_REGISTER)
    if body.website:  # bot filled the hidden field
        raise AppError("No se pudo completar el registro", "rejected", 400)
    b = _business_by_slug(db, slug)
    program = _active_program(db, b)
    actor = Actor(ip=ip, user_agent=request.headers.get("user-agent"), source="public")
    result = register_customer(db, b, program, RegistrationInput(
        name=body.name, email=body.email, phone=body.phone, birthdate=body.birthdate,
        accept_terms=body.accept_terms, locale="es",
        consents={"email": body.consent_email, "sms": body.consent_sms, "whatsapp": body.consent_whatsapp},
    ), actor)
    events.emit(db, result.events)
    db.commit()
    events.kick()
    return {"created": result.created, "card_url": card_url(result.card.serial), "serial": result.card.serial,
            "access_key": card_access_key(result.card.serial)}


def _card_by_serial(db: Session, serial: str, k: str) -> LoyaltyCard:
    if not verify_signature("card-access", serial, k, 18):
        raise NotFound("Tarjeta no encontrada")
    with rls_scope(db, bypass=True):
        card = db.scalar(select(LoyaltyCard).where(LoyaltyCard.serial == serial))
    if not card:
        raise NotFound("Tarjeta no encontrada")
    set_rls(db, tenant_id=card.tenant_id)
    return db.get(LoyaltyCard, card.id)


@router.get("/cards/{serial}")
def customer_card(serial: str, k: str = Query(max_length=64), db: Session = Depends(get_db)):
    card = _card_by_serial(db, serial, k)
    b = db.get(Business, card.business_id)
    summary = engine.card_summary(db, card)
    summary["qr_payload"] = engine.card_qr_payload(db, card) if card.status == CardStatus.active else None
    summary["business"] = {"name": b.name, "logo_url": storage.public_url(b.logo_path),
                           "primary_color": b.primary_color, "secondary_color": b.secondary_color,
                           "text_color": b.text_color, "slug": b.slug}
    summary["program"]["terms"] = card.program.terms
    summary["program"]["reward_description"] = card.program.reward_description
    c = card.customer
    summary["consents"] = {"email": c.consent_email, "sms": c.consent_sms, "whatsapp": c.consent_whatsapp}
    from app.services.wallet import status as wallet_status

    summary["wallet"] = wallet_status.public_links(db, card, k)
    db.commit()  # active_qr may create the first token
    return summary


@router.get("/cards/{serial}/qr.png")
def customer_card_qr(serial: str, k: str = Query(max_length=64), db: Session = Depends(get_db)):
    card = _card_by_serial(db, serial, k)
    if card.status != CardStatus.active:
        raise NotFound("Tarjeta no activa")
    payload = engine.card_qr_payload(db, card)
    db.commit()
    return Response(qr.png(payload, box_size=10), media_type="image/png", headers={"Cache-Control": "no-store"})


class ConsentUpdate(BaseModel):
    email: bool | None = None
    sms: bool | None = None
    whatsapp: bool | None = None


@router.post("/cards/{serial}/consents")
def update_consents(serial: str, body: ConsentUpdate, request: Request, k: str = Query(max_length=64),
                    db: Session = Depends(get_db)):
    """Customer self-service preferences (from their card page)."""
    card = _card_by_serial(db, serial, k)
    b = db.get(Business, card.business_id)
    actor = Actor(ip=client_ip(request), user_agent=request.headers.get("user-agent"), source="public")
    for ch, val in body.model_dump(exclude_none=True).items():
        set_consent(db, card.customer, b, ch, val, actor, "customer_portal")
    db.commit()
    c = card.customer
    return {"email": c.consent_email, "sms": c.consent_sms, "whatsapp": c.consent_whatsapp}


# ---------------------------------------------------------------- one-click unsubscribe
class UnsubscribeIn(BaseModel):
    c: uuid.UUID
    ch: str = Field(pattern="^(email|sms|whatsapp)$")
    t: str = Field(max_length=64)


@router.post("/unsubscribe")
def unsubscribe(body: UnsubscribeIn, request: Request, db: Session = Depends(get_db)):
    if not verify_signature("unsubscribe", f"{body.c}:{body.ch}", body.t, 16):
        raise AppError("Enlace de baja no válido", "invalid_token", 400)
    with rls_scope(db, bypass=True):
        customer = db.get(Customer, body.c)
    if not customer:
        return {"ok": True}  # already erased: nothing to do
    set_rls(db, tenant_id=customer.tenant_id)
    customer = db.get(Customer, body.c)
    b = db.get(Business, customer.business_id)
    set_consent(db, customer, b, body.ch, False,
                Actor(ip=client_ip(request), user_agent=request.headers.get("user-agent"), source="public"),
                "unsubscribe_link")
    db.commit()
    return {"ok": True, "business": b.name, "channel": body.ch}


@router.get("/cards/{serial}/wallet/apple.pkpass")
def download_apple_pass(serial: str, k: str = Query(max_length=64), db: Session = Depends(get_db)):
    from app.services.wallet import apple

    card = _card_by_serial(db, serial, k)
    if card.status != CardStatus.active:
        raise NotFound("Tarjeta no activa")
    if not apple.is_configured():
        raise AppError("Apple Wallet todavía no está activado en esta plataforma", "wallet_not_configured", 503,
                       details={"missing": apple.missing()})
    apple.ensure_pass(db, card)
    data = apple.build_pkpass(db, card)
    db.commit()
    return Response(data, media_type="application/vnd.apple.pkpass",
                    headers={"Content-Disposition": f'attachment; filename="{serial}.pkpass"'})
