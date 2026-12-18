"""Customers: registration (public QR page or staff), consents, GDPR rights."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

import phonenumbers
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import sha256_hex
from app.models import (
    Business,
    CommunicationConsent,
    Customer,
    CustomerStatus,
    LoyaltyCard,
    LoyaltyProgram,
    SuppressionEntry,
    Tenant,
)
from app.services import loyalty_engine as engine
from app.services import plans
from app.services.audit import Actor, audit

CONSENT_VERSION = "2026-12-v1"
TERMS_VERSION = "2026-12-v1"
MARKETING_CHANNELS = ("email", "sms", "whatsapp")


def consent_text(channel: str, business_name: str) -> str:
    label = {"email": "correo electrónico", "sms": "SMS", "whatsapp": "WhatsApp"}[channel]
    return (
        f"Acepto recibir comunicaciones comerciales de {business_name} por {label} "
        f"(ofertas, novedades y recompensas). Puedo darme de baja en cualquier momento."
    )


def terms_text(business_name: str) -> str:
    return (
        f"Acepto las condiciones del programa de fidelización de {business_name} y el tratamiento de mis datos "
        f"para gestionar mi tarjeta, según la política de privacidad."
    )


def normalize_email(email: str | None) -> str | None:
    if not email or not email.strip():
        return None
    try:
        return validate_email(email.strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise AppError("El email no es válido", "invalid_email", 422) from exc


def normalize_phone(phone: str | None, country: str = "ES") -> str | None:
    if not phone or not phone.strip():
        return None
    try:
        p = phonenumbers.parse(phone, country)
    except phonenumbers.NumberParseException as exc:
        raise AppError("El teléfono no es válido", "invalid_phone", 422) from exc
    if not phonenumbers.is_valid_number(p):
        raise AppError("El teléfono no es válido", "invalid_phone", 422)
    return phonenumbers.format_number(p, phonenumbers.PhoneNumberFormat.E164)


def address_hash(channel: str, address: str) -> str:
    return sha256_hex(f"{channel}:{address.strip().lower()}")


@dataclass
class RegistrationInput:
    name: str | None
    email: str | None
    phone: str | None
    birthdate: date | None
    accept_terms: bool
    consents: dict[str, bool]  # {"email": True, "sms": False, "whatsapp": False}
    locale: str = "es"


@dataclass
class RegistrationResult:
    customer: Customer
    card: LoyaltyCard
    created: bool
    events: list[dict]


def validate_fields(business: Business, data: RegistrationInput) -> None:
    fields = business.registration_fields or {}
    missing = []
    for f in ("name", "email", "phone", "birthdate"):
        if fields.get(f, "optional" if f != "birthdate" else "hidden") == "required" and not getattr(data, f):
            missing.append(f)
    if missing:
        raise AppError("Faltan campos obligatorios", "missing_fields", 422, details=missing)
    if not data.email and not data.phone:
        raise AppError("Indica tu email o tu teléfono", "contact_required", 422)
    if not data.accept_terms:
        raise AppError("Debes aceptar las condiciones del programa", "terms_required", 422)


def find_existing(db: Session, business_id: uuid.UUID, email: str | None, phone: str | None) -> Customer | None:
    conds = []
    if email:
        conds.append(Customer.email == email)
    if phone:
        conds.append(Customer.phone_e164 == phone)
    if not conds:
        return None
    return db.scalar(select(Customer).where(Customer.business_id == business_id, or_(*conds)).limit(1))


def register_customer(db: Session, business: Business, program: LoyaltyProgram, data: RegistrationInput,
                      actor: Actor, source: str = "qr") -> RegistrationResult:
    """Create (or recover) a customer and their card. Runs inside the business' tenant RLS scope."""
    validate_fields(business, data)
    email = normalize_email(data.email)
    phone = normalize_phone(data.phone, business.country)

    existing = find_existing(db, business.id, email, phone)
    if existing:
        if existing.status == CustomerStatus.blocked:
            raise AppError("No es posible registrarse. Contacta con el establecimiento.", "customer_blocked", 403)
        if existing.status != CustomerStatus.erased:
            # Duplicate registration → return the existing card instead of creating a new one.
            # Consents are only *added* here when explicitly granted again (never silently revoked).
            _apply_consents(db, existing, business, {k: v for k, v in data.consents.items() if v}, actor,
                            "registration_form")
            card = engine.issue_card(db, program, existing, actor).card
            return RegistrationResult(existing, card, False, [])

    tenant = db.get(Tenant, business.tenant_id)
    plans.check_live_limit(db, tenant, "max_customers")
    now = datetime.now(UTC)
    customer = Customer(
        tenant_id=business.tenant_id, business_id=business.id, name=(data.name or "").strip() or None,
        email=email, phone_e164=phone, birthdate=data.birthdate, locale=data.locale, source=source,
        terms_accepted_at=now, terms_version=TERMS_VERSION,
    )
    db.add(customer)
    db.flush()
    db.add(CommunicationConsent(
        tenant_id=customer.tenant_id, customer_id=customer.id, channel="terms", purpose="terms", granted=True,
        text_version=TERMS_VERSION, text_snapshot=terms_text(business.name), source="registration_form",
        ip=actor.ip, user_agent=(actor.user_agent or "")[:400] or None, actor_user_id=actor.user_id,
    ))
    _apply_consents(db, customer, business, data.consents, actor, "registration_form" if source == "qr" else "admin")
    issued = engine.issue_card(db, program, customer, actor)
    events = [{"type": "customer_registered", "tenant_id": str(customer.tenant_id),
               "business_id": str(business.id), "customer_id": str(customer.id), "card_id": str(issued.card.id)}]
    events += issued.events
    return RegistrationResult(customer, issued.card, True, events)


def _apply_consents(db: Session, customer: Customer, business: Business, consents: dict[str, bool], actor: Actor,
                    source: str) -> None:
    for channel in MARKETING_CHANNELS:
        if channel not in consents:
            continue
        granted = bool(consents[channel])
        if channel == "email" and granted and not customer.email:
            continue
        if channel in ("sms", "whatsapp") and granted and not customer.phone_e164:
            continue
        set_consent(db, customer, business, channel, granted, actor, source)


def set_consent(db: Session, customer: Customer, business: Business, channel: str, granted: bool, actor: Actor,
                source: str) -> bool:
    """Record a consent change (append-only history). Returns True if the state changed."""
    attr = f"consent_{channel}"
    if getattr(customer, attr) == granted:
        return False
    setattr(customer, attr, granted)
    db.add(CommunicationConsent(
        tenant_id=customer.tenant_id, customer_id=customer.id, channel=channel, purpose="marketing",
        granted=granted, text_version=CONSENT_VERSION, text_snapshot=consent_text(channel, business.name),
        source=source, ip=actor.ip, user_agent=(actor.user_agent or "")[:400] or None, actor_user_id=actor.user_id,
    ))
    if not granted:
        address = customer.email if channel == "email" else customer.phone_e164
        if address:
            suppress(db, customer.tenant_id, channel, address, "unsubscribe")
    return True


def suppress(db: Session, tenant_id: uuid.UUID, channel: str, address: str, reason: str) -> None:
    h = address_hash(channel, address)
    if not db.scalar(select(SuppressionEntry.id).where(SuppressionEntry.tenant_id == tenant_id,
                                                        SuppressionEntry.channel == channel,
                                                        SuppressionEntry.address_hash == h)):
        db.add(SuppressionEntry(tenant_id=tenant_id, channel=channel, address_hash=h, reason=reason))


def is_suppressed(db: Session, tenant_id: uuid.UUID, channel: str, address: str) -> bool:
    return bool(db.scalar(select(SuppressionEntry.id).where(
        SuppressionEntry.tenant_id == tenant_id, SuppressionEntry.channel == channel,
        SuppressionEntry.address_hash == address_hash(channel, address))))


# ---------------------------------------------------------------- GDPR
def export_customer(db: Session, customer: Customer) -> dict:
    from app.models import LoyaltyTransaction, RewardRedemption  # local import to keep module light

    cards = db.scalars(select(LoyaltyCard).where(LoyaltyCard.customer_id == customer.id)).all()
    txs = db.scalars(select(LoyaltyTransaction).where(LoyaltyTransaction.customer_id == customer.id)
                     .order_by(LoyaltyTransaction.created_at)).all()
    reds = db.scalars(select(RewardRedemption).where(RewardRedemption.customer_id == customer.id)).all()
    consents = db.scalars(select(CommunicationConsent).where(CommunicationConsent.customer_id == customer.id)
                          .order_by(CommunicationConsent.created_at)).all()
    return {
        "customer": {
            "id": str(customer.id), "name": customer.name, "email": customer.email, "phone": customer.phone_e164,
            "birthdate": customer.birthdate.isoformat() if customer.birthdate else None,
            "created_at": customer.created_at.isoformat(), "visits_count": customer.visits_count,
            "last_visit_at": customer.last_visit_at.isoformat() if customer.last_visit_at else None,
        },
        "cards": [{"serial": c.serial, "status": c.status.value, "stamps": c.stamps_balance,
                   "points": c.points_balance, "created_at": c.created_at.isoformat()} for c in cards],
        "transactions": [{"type": t.type.value, "stamps_delta": t.stamps_delta, "points_delta": t.points_delta,
                          "reason": t.reason, "created_at": t.created_at.isoformat()} for t in txs],
        "rewards": [{"name": r.reward_name, "status": r.status.value, "unlocked_at": r.unlocked_at.isoformat()}
                    for r in reds],
        "consents": [{"channel": c.channel, "purpose": c.purpose, "granted": c.granted, "version": c.text_version,
                      "text": c.text_snapshot, "source": c.source, "created_at": c.created_at.isoformat()}
                     for c in consents],
    }


def erase_customer(db: Session, customer: Customer, actor: Actor, reason: str) -> None:
    """Right to erasure: anonymise personal data, revoke marketing, close cards. The ledger keeps
    pseudonymous movements (no personal data) for accounting/fraud integrity."""
    for ch in MARKETING_CHANNELS:
        address = customer.email if ch == "email" else customer.phone_e164
        if address:
            suppress(db, customer.tenant_id, ch, address, "erasure")
        setattr(customer, f"consent_{ch}", False)
    customer.name = None
    customer.email = None
    customer.phone_e164 = None
    customer.birthdate = None
    customer.notes = None
    customer.tags = []
    customer.status = CustomerStatus.erased
    customer.erased_at = datetime.now(UTC)
    for card in db.scalars(select(LoyaltyCard).where(LoyaltyCard.customer_id == customer.id)):
        card.status = engine.CardStatus.closed
        card.version += 1
    audit(db, "customer.erased", actor, tenant_id=customer.tenant_id, entity_type="customer",
          entity_id=customer.id, data={"reason": reason})
