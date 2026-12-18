"""Stripe Billing: checkout, customer portal and signed webhooks.

Stripe is the source of truth for paid subscriptions; webhooks update our `subscriptions`,
`payments` and the tenant's plan. Requires STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET and a
`stripe_price_id` on each sellable plan.
"""

import logging
from datetime import UTC, datetime

import stripe
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Ctx, require, tenant_ctx
from app.core.config import settings
from app.core.db import get_db, set_rls
from app.core.errors import AppError, NotFound
from app.models import Payment, Plan, Subscription, SubscriptionStatus, Tenant, TenantStatus
from app.services.audit import Actor, audit

router = APIRouter(prefix="/billing", tags=["billing"])
log = logging.getLogger("app.billing")


def _client() -> stripe.StripeClient:
    if not settings.STRIPE_SECRET_KEY:
        raise AppError("Los pagos con Stripe todavía no están configurados", "stripe_not_configured", 503)
    return stripe.StripeClient(settings.STRIPE_SECRET_KEY)


def _latest_sub(db: Session, tenant_id) -> Subscription | None:
    return db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id)
                     .order_by(Subscription.created_at.desc()).limit(1))


@router.get("/status")
def billing_status(ctx: Ctx = Depends(tenant_ctx)):
    sub = _latest_sub(ctx.db, ctx.tenant_id)
    plans = ctx.db.scalars(select(Plan).where(Plan.is_active.is_(True), Plan.is_public.is_(True))
                           .order_by(Plan.sort_order)).all()
    return {
        "subscription": None if not sub else {
            "status": sub.status, "plan_code": sub.plan.code, "trial_end": sub.trial_end,
            "current_period_end": sub.current_period_end, "cancel_at_period_end": sub.cancel_at_period_end,
            "managed_by_stripe": bool(sub.stripe_subscription_id)},
        "plans": [{"code": p.code, "name": p.name, "description": p.description,
                   "price_monthly_cents": p.price_monthly_cents, "currency": p.currency, "features": p.features,
                   "limits": p.limits, "purchasable": bool(p.stripe_price_id)} for p in plans],
        "stripe_configured": bool(settings.STRIPE_SECRET_KEY),
    }


class CheckoutIn(BaseModel):
    plan_code: str


@router.post("/checkout")
def checkout(body: CheckoutIn, ctx: Ctx = Depends(require("billing.manage"))):
    plan = ctx.db.scalar(select(Plan).where(Plan.code == body.plan_code, Plan.is_active.is_(True)))
    if not plan or not plan.stripe_price_id:
        raise NotFound("Ese plan no se puede contratar online todavía")
    client = _client()
    sub = _latest_sub(ctx.db, ctx.tenant_id)
    params = {
        "mode": "subscription",
        "line_items": [{"price": plan.stripe_price_id, "quantity": 1}],
        "client_reference_id": str(ctx.tenant_id),
        "subscription_data": {"metadata": {"tenant_id": str(ctx.tenant_id), "plan_code": plan.code}},
        "success_url": f"{settings.PUBLIC_BASE_URL}/app/facturacion?ok=1",
        "cancel_url": f"{settings.PUBLIC_BASE_URL}/app/facturacion",
        "allow_promotion_codes": True,
    }
    if sub and sub.stripe_customer_id:
        params["customer"] = sub.stripe_customer_id
    else:
        params["customer_email"] = ctx.user.email
    if sub and sub.status == SubscriptionStatus.trialing and sub.trial_end and sub.trial_end > datetime.now(UTC):
        params["subscription_data"]["trial_end"] = int(sub.trial_end.timestamp())
    session = client.v1.checkout.sessions.create(params=params)
    return {"url": session.url}


@router.post("/portal")
def portal(ctx: Ctx = Depends(require("billing.manage"))):
    sub = _latest_sub(ctx.db, ctx.tenant_id)
    if not sub or not sub.stripe_customer_id:
        raise AppError("Aún no hay una suscripción de pago asociada", "no_stripe_customer", 404)
    s = _client().v1.billing_portal.sessions.create(params={
        "customer": sub.stripe_customer_id, "return_url": f"{settings.PUBLIC_BASE_URL}/app/facturacion"})
    return {"url": s.url}


# ---------------------------------------------------------------- webhook
STATUS_MAP = {"trialing": SubscriptionStatus.trialing, "active": SubscriptionStatus.active,
              "past_due": SubscriptionStatus.past_due, "canceled": SubscriptionStatus.canceled,
              "incomplete": SubscriptionStatus.incomplete, "incomplete_expired": SubscriptionStatus.canceled,
              "unpaid": SubscriptionStatus.unpaid, "paused": SubscriptionStatus.past_due}


def _ts(v) -> datetime | None:
    return datetime.fromtimestamp(v, UTC) if v else None


@router.post("/webhook", include_in_schema=False)
async def webhook(request: Request, db: Session = Depends(get_db)):
    if not settings.STRIPE_WEBHOOK_SECRET:
        raise AppError("Webhook de Stripe no configurado", "stripe_not_configured", 503)
    payload = await request.body()
    try:
        stripe.Webhook.construct_event(payload, request.headers.get("stripe-signature", ""),
                                               settings.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError):
        raise AppError("Firma de webhook inválida", "invalid_signature", 400)
    import json

    data = json.loads(payload)  # signature verified above; work with plain dicts
    set_rls(db, bypass=True)
    handle_event(db, data["type"], data["data"]["object"])
    db.commit()
    return {"received": True}


def handle_event(db: Session, etype: str, obj: dict) -> None:
    if etype.startswith("customer.subscription."):
        _sync_subscription(db, obj)
    elif etype == "checkout.session.completed" and obj.get("mode") == "subscription":
        tenant_id = obj.get("client_reference_id")
        sub = _latest_sub(db, tenant_id) if tenant_id else None
        if sub:
            sub.stripe_customer_id = obj.get("customer")
            sub.stripe_subscription_id = obj.get("subscription")
    elif etype in ("invoice.paid", "invoice.payment_failed"):
        sub = db.scalar(select(Subscription).where(Subscription.stripe_subscription_id == _invoice_sub_id(obj)))
        if not sub:
            log.warning("invoice for unknown subscription", extra={"invoice": obj.get("id")})
            return
        pay = db.scalar(select(Payment).where(Payment.stripe_invoice_id == obj["id"]))
        if not pay:
            pay = Payment(tenant_id=sub.tenant_id, subscription_id=sub.id, stripe_invoice_id=obj["id"],
                          amount_cents=obj.get("amount_paid") or obj.get("amount_due") or 0, status="pending")
            db.add(pay)
        pay.currency = (obj.get("currency") or "eur").upper()
        pay.hosted_invoice_url = obj.get("hosted_invoice_url")
        pay.status = "paid" if etype == "invoice.paid" else "failed"
        if etype == "invoice.paid":
            pay.paid_at = datetime.now(UTC)
            pay.amount_cents = obj.get("amount_paid") or pay.amount_cents
        audit(db, f"billing.{etype}", Actor.system("stripe"), tenant_id=sub.tenant_id, entity_type="payment",
              entity_id=obj["id"], data={"amount": pay.amount_cents})


def _invoice_sub_id(obj: dict) -> str | None:
    if obj.get("subscription"):
        return obj["subscription"]
    parent = (obj.get("parent") or {}).get("subscription_details") or {}  # newer API versions
    return parent.get("subscription")


def _sync_subscription(db: Session, obj: dict) -> None:
    tenant_id = (obj.get("metadata") or {}).get("tenant_id")
    sub = db.scalar(select(Subscription).where(Subscription.stripe_subscription_id == obj["id"]))
    if not sub and tenant_id:
        sub = _latest_sub(db, tenant_id)
    if not sub:
        log.warning("subscription event for unknown tenant", extra={"sub": obj.get("id")})
        return
    tenant = db.get(Tenant, sub.tenant_id)
    items = (obj.get("items") or {}).get("data") or []
    price_id = items[0]["price"]["id"] if items else None
    plan = db.scalar(select(Plan).where(Plan.stripe_price_id == price_id)) if price_id else None
    sub.stripe_subscription_id = obj["id"]
    sub.stripe_customer_id = obj.get("customer")
    sub.status = STATUS_MAP.get(obj.get("status"), SubscriptionStatus.incomplete)
    sub.cancel_at_period_end = bool(obj.get("cancel_at_period_end"))
    sub.trial_end = _ts(obj.get("trial_end"))
    period_end = obj.get("current_period_end") or (items[0].get("current_period_end") if items else None)
    period_start = obj.get("current_period_start") or (items[0].get("current_period_start") if items else None)
    sub.current_period_end, sub.current_period_start = _ts(period_end), _ts(period_start)
    sub.canceled_at = _ts(obj.get("canceled_at"))
    if plan:
        sub.plan_id = plan.id
        sub.price_monthly_cents = plan.price_monthly_cents
        tenant.plan_id = plan.id
    if sub.status in (SubscriptionStatus.active, SubscriptionStatus.trialing) and tenant.status == TenantStatus.pending:
        tenant.status = TenantStatus.active
    audit(db, "billing.subscription_synced", Actor.system("stripe"), tenant_id=tenant.id, entity_type="subscription",
          entity_id=obj["id"], data={"status": sub.status.value, "plan": plan.code if plan else None})
