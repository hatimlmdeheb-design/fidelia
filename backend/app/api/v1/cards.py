"""Staff operations: scan, stamps, points, redemptions, corrections. All validated server-side."""

import re
import uuid

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import Ctx, require
from app.core.errors import AppError, NotFound
from app.models import Employee, LoyaltyCard, LoyaltyTransaction, User
from app.services import events
from app.services import loyalty_engine as engine
from app.services.audit import audit

router = APIRouter(tags=["cards"])
_KEY = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def _idem(key: str | None) -> str | None:
    if key is None:
        return None
    if not _KEY.match(key):
        raise AppError("Idempotency-Key inválida (8-64 caracteres alfanuméricos o guiones)", "bad_idempotency_key")
    return key


def _card(ctx: Ctx, card_id: uuid.UUID) -> LoyaltyCard:
    card = ctx.db.get(LoyaltyCard, card_id)  # RLS: only this tenant's cards are visible
    if not card or card.business_id != ctx.business_id:
        raise NotFound("Tarjeta no encontrada en este negocio", "card_not_found")
    return card


def _tx_out(t: LoyaltyTransaction, names: dict | None = None) -> dict:
    return {"id": t.id, "type": t.type.value, "stamps_delta": t.stamps_delta, "points_delta": t.points_delta,
            "stamps_before": t.stamps_before, "stamps_after": t.stamps_after, "points_before": t.points_before,
            "points_after": t.points_after, "amount_cents": t.amount_cents, "reason": t.reason, "source": t.source,
            "employee_id": t.employee_id, "employee_name": (names or {}).get(t.employee_id),
            "reverses_id": t.reverses_id, "created_at": t.created_at}


def _result(ctx: Ctx, r: engine.OperationResult) -> dict:
    if not r.replayed:
        events.emit(ctx.db, r.events)
    ctx.db.commit()
    if not r.replayed:
        events.kick()
    ctx.db.refresh(r.card)
    return {
        "replayed": r.replayed,
        "card": engine.card_summary(ctx.db, r.card),
        "transactions": [_tx_out(t) for t in r.transactions],
        "unlocked_rewards": [{"id": u.id, "name": u.reward_name} for u in r.unlocked],
        "redeemed": None if not r.redeemed else {"id": r.redeemed.id, "name": r.redeemed.reward_name},
    }


class ScanIn(BaseModel):
    payload: str = Field(min_length=10, max_length=300)


@router.post("/scan/identify")
def identify(body: ScanIn, ctx: Ctx = Depends(require("cards.scan"))):
    card = engine.find_card_by_qr(ctx.db, body.payload, ctx.business_id)
    return engine.card_summary(ctx.db, card)


@router.get("/cards/search")
def search_cards(q: str = Query(min_length=2, max_length=100), ctx: Ctx = Depends(require("cards.scan"))):
    """Manual identification when the customer has no phone at hand: by phone, email or serial."""
    from app.models import Customer

    like = f"%{q.strip()}%"
    rows = ctx.db.execute(
        select(LoyaltyCard).join(Customer, Customer.id == LoyaltyCard.customer_id)
        .where(LoyaltyCard.business_id == ctx.business_id)
        .where((Customer.phone_e164.ilike(like)) | (Customer.email.ilike(like)) | (Customer.name.ilike(like))
               | (LoyaltyCard.serial == q.strip().upper()))
        .limit(10)
    ).scalars().all()
    return [engine.card_summary(ctx.db, c) for c in rows]


@router.get("/cards/{card_id}")
def get_card(card_id: uuid.UUID, ctx: Ctx = Depends(require("cards.scan"))):
    return engine.card_summary(ctx.db, _card(ctx, card_id))


class StampIn(BaseModel):
    quantity: int = Field(1, ge=1, le=100)
    reason: str | None = Field(None, max_length=300)


@router.post("/cards/{card_id}/stamps")
def add_stamps(card_id: uuid.UUID, body: StampIn, ctx: Ctx = Depends(require("stamps.add")),
               idempotency_key: str | None = Header(None)):
    _card(ctx, card_id)
    r = engine.add_stamps(ctx.db, card_id, ctx.actor("scan"), quantity=body.quantity,
                          idempotency_key=_idem(idempotency_key), reason=body.reason)
    return _result(ctx, r)


class PointsIn(BaseModel):
    points: int | None = Field(None, ge=0, le=1_000_000)
    amount_cents: int | None = Field(None, ge=1)
    reason: str | None = Field(None, max_length=300)


@router.post("/cards/{card_id}/points")
def add_points(card_id: uuid.UUID, body: PointsIn, ctx: Ctx = Depends(require("points.add")),
               idempotency_key: str | None = Header(None)):
    _card(ctx, card_id)
    if body.points is not None and not ctx.has("transactions.correct"):
        # free-form points only for managers; staff use the program's fixed rule or the amount spent
        raise AppError("Solo un encargado puede indicar puntos manualmente", "missing_permission", 403)
    r = engine.add_points(ctx.db, card_id, ctx.actor("scan"), points=body.points, amount_cents=body.amount_cents,
                          idempotency_key=_idem(idempotency_key), reason=body.reason)
    return _result(ctx, r)


class RedeemIn(BaseModel):
    redemption_id: uuid.UUID | None = None
    reward_id: uuid.UUID | None = None


@router.post("/cards/{card_id}/redeem")
def redeem(card_id: uuid.UUID, body: RedeemIn, ctx: Ctx = Depends(require("rewards.redeem")),
           idempotency_key: str | None = Header(None)):
    _card(ctx, card_id)
    r = engine.redeem(ctx.db, card_id, ctx.actor("scan"), redemption_id=body.redemption_id,
                      reward_id=body.reward_id, idempotency_key=_idem(idempotency_key))
    return _result(ctx, r)


@router.get("/cards/{card_id}/transactions")
def card_transactions(card_id: uuid.UUID, ctx: Ctx = Depends(require("cards.scan")),
                      page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    _card(ctx, card_id)
    stmt = select(LoyaltyTransaction).where(LoyaltyTransaction.card_id == card_id)
    if not ctx.has("transactions.view_all"):
        stmt = stmt.where(LoyaltyTransaction.employee_id == (ctx.employee.id if ctx.employee else None))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(stmt.order_by(LoyaltyTransaction.created_at.desc())
                          .offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [_tx_out(t, _employee_names(ctx, rows)) for t in rows], "total": total}


def _employee_names(ctx: Ctx, rows) -> dict:
    ids = {t.employee_id for t in rows if t.employee_id}
    if not ids:
        return {}
    res = ctx.db.execute(select(Employee.id, Employee.display_name, User.full_name)
                         .join(User, User.id == Employee.user_id).where(Employee.id.in_(ids))).all()
    return {i: d or f for i, d, f in res}


@router.get("/transactions")
def list_transactions(ctx: Ctx = Depends(require("transactions.view_own")),
                      page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                      type: str | None = None):
    stmt = select(LoyaltyTransaction).where(LoyaltyTransaction.business_id == ctx.business_id)
    if not ctx.has("transactions.view_all"):
        stmt = stmt.where(LoyaltyTransaction.employee_id == (ctx.employee.id if ctx.employee else None))
    if type:
        stmt = stmt.where(LoyaltyTransaction.type == type)
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(stmt.order_by(LoyaltyTransaction.created_at.desc())
                          .offset((page - 1) * page_size).limit(page_size)).all()
    names = _employee_names(ctx, rows)
    return {"items": [_tx_out(t, names) for t in rows], "total": total, "page": page, "page_size": page_size}


class CorrectionIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.post("/transactions/{tx_id}/correct")
def correct(tx_id: uuid.UUID, body: CorrectionIn, ctx: Ctx = Depends(require("transactions.correct")),
            idempotency_key: str | None = Header(None)):
    tx = ctx.db.get(LoyaltyTransaction, tx_id)
    if not tx or tx.business_id != ctx.business_id:
        raise NotFound("Operación no encontrada")
    r = engine.correct(ctx.db, tx_id, ctx.actor("manual"), body.reason, idempotency_key=_idem(idempotency_key))
    audit(ctx.db, "transaction.corrected", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="transaction",
          entity_id=tx_id, data={"reason": body.reason})
    return _result(ctx, r)


@router.post("/rewards/redemptions/{redemption_id}/cancel")
def cancel_reward(redemption_id: uuid.UUID, body: CorrectionIn, ctx: Ctx = Depends(require("transactions.correct"))):
    r = engine.cancel_reward(ctx.db, redemption_id, ctx.actor("manual"), body.reason)
    if r.card.business_id != ctx.business_id:
        raise NotFound("Recompensa no encontrada")
    audit(ctx.db, "reward.cancelled", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="redemption",
          entity_id=redemption_id, data={"reason": body.reason})
    return _result(ctx, r)


@router.post("/cards/{card_id}/rotate-qr")
def rotate_qr(card_id: uuid.UUID, ctx: Ctx = Depends(require("customers.manage"))):
    card = _card(ctx, card_id)
    engine.rotate_qr(ctx.db, card)
    audit(ctx.db, "card.qr_rotated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="card", entity_id=card.id)
    events.emit(ctx.db, [{"type": "card_updated", "tenant_id": str(card.tenant_id), "card_id": str(card.id),
                          "business_id": str(card.business_id), "customer_id": str(card.customer_id)}])
    ctx.db.commit()
    events.kick()
    return {"ok": True}
