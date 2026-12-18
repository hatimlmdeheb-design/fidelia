"""Loyalty engine: the only place where balances change.

Guarantees
* Transactional: each operation locks the card row (SELECT … FOR UPDATE) and writes the
  balance change + immutable ledger entries in the same DB transaction.
* Idempotent: operations carry an idempotency key; replays return the original result.
* Auditable: every movement stores actor, reason, before/after balances. Corrections are
  new entries that reference the original (`reverses_id`); history is never edited.
* Anti-fraud: per-card cooldown and daily cap, max units per operation.
"""

import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.models import (
    CardStatus,
    Customer,
    CustomerStatus,
    LoyaltyCard,
    LoyaltyProgram,
    LoyaltyTransaction,
    ProgramType,
    QRToken,
    RedemptionStatus,
    Reward,
    RewardRedemption,
    TxType,
    Visit,
)
from app.services import qr
from app.services.audit import Actor

STAMP_TYPES = (ProgramType.stamps, ProgramType.visits)
POINT_TYPES = (ProgramType.points, ProgramType.spend, ProgramType.custom)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class OperationResult:
    card: LoyaltyCard
    transactions: list[LoyaltyTransaction]
    unlocked: list[RewardRedemption] = field(default_factory=list)
    redeemed: RewardRedemption | None = None
    replayed: bool = False
    events: list[dict] = field(default_factory=list)


class LoyaltyError(AppError):
    code = "loyalty_rule"
    status_code = 422


# ---------------------------------------------------------------- card issuance
def new_serial() -> str:
    return secrets.token_hex(10).upper()  # 20 hex chars, public, unguessable


def issue_card(db: Session, program: LoyaltyProgram, customer: Customer, actor: Actor) -> OperationResult:
    if not program.is_active:
        raise LoyaltyError("El programa de fidelización está desactivado")
    if not program.allow_multiple_cards:
        existing = db.scalar(
            select(LoyaltyCard).where(
                LoyaltyCard.program_id == program.id,
                LoyaltyCard.customer_id == customer.id,
                LoyaltyCard.status.in_([CardStatus.active, CardStatus.suspended]),
            )
        )
        if existing:
            return OperationResult(card=existing, transactions=[], replayed=True)
    card = LoyaltyCard(
        tenant_id=program.tenant_id,
        business_id=program.business_id,
        program_id=program.id,
        customer_id=customer.id,
        serial=new_serial(),
        expires_at=utcnow() + timedelta(days=program.card_expiry_days) if program.card_expiry_days else None,
        last_activity_at=utcnow(),
    )
    db.add(card)
    db.flush()
    db.add(QRToken(tenant_id=card.tenant_id, card_id=card.id, public_id=qr.new_public_id()))
    result = OperationResult(card=card, transactions=[])
    result.events.append(_event("card_issued", card))

    welcome_stamps = program.welcome_stamps if program.type in STAMP_TYPES else 0
    welcome_points = program.welcome_points if program.type in POINT_TYPES else 0
    if welcome_stamps or welcome_points:
        tx = _ledger(db, card, TxType.welcome_bonus, actor, stamps=welcome_stamps, points=welcome_points,
                     reason="Bonificación de bienvenida", key=f"welcome:{card.id}")
        result.transactions.append(tx)
        _unlock_threshold_rewards(db, card, program, actor, result)
    db.flush()
    return result


def active_qr(db: Session, card: LoyaltyCard) -> QRToken:
    tok = db.scalar(
        select(QRToken).where(QRToken.card_id == card.id, QRToken.revoked_at.is_(None)).order_by(QRToken.created_at.desc())
    )
    if not tok:
        tok = QRToken(tenant_id=card.tenant_id, card_id=card.id, public_id=qr.new_public_id())
        db.add(tok)
        db.flush()
    return tok


def card_qr_payload(db: Session, card: LoyaltyCard) -> str:
    return qr.card_payload(active_qr(db, card).public_id)


def rotate_qr(db: Session, card: LoyaltyCard) -> QRToken:
    for t in db.scalars(select(QRToken).where(QRToken.card_id == card.id, QRToken.revoked_at.is_(None))):
        t.revoked_at = utcnow()
    tok = QRToken(tenant_id=card.tenant_id, card_id=card.id, public_id=qr.new_public_id())
    db.add(tok)
    card.version += 1
    db.flush()
    return tok


def find_card_by_qr(db: Session, payload: str, business_id: uuid.UUID) -> LoyaltyCard:
    """RLS restricts the lookup to the current tenant; business_id restricts it to the location."""
    public_id = qr.parse_card_payload(payload)
    if not public_id:
        raise NotFound("Código QR no válido", "invalid_qr")
    tok = db.scalar(select(QRToken).where(QRToken.public_id == public_id))
    if not tok:
        raise NotFound("Tarjeta no encontrada en este negocio", "card_not_found")
    if tok.revoked_at:
        raise LoyaltyError("Este código QR ha sido sustituido. Pide al cliente que actualice su tarjeta.", "qr_revoked")
    card = db.get(LoyaltyCard, tok.card_id)
    if not card or card.business_id != business_id:
        raise NotFound("Tarjeta no encontrada en este negocio", "card_not_found")
    return card


# ---------------------------------------------------------------- helpers
def _event(kind: str, card: LoyaltyCard, **extra) -> dict:
    return {"type": kind, "tenant_id": str(card.tenant_id), "business_id": str(card.business_id),
            "card_id": str(card.id), "customer_id": str(card.customer_id), **extra}


def _lock_card(db: Session, card_id: uuid.UUID) -> LoyaltyCard:
    card = db.scalar(select(LoyaltyCard).where(LoyaltyCard.id == card_id).with_for_update(of=LoyaltyCard))
    if not card:
        raise NotFound("Tarjeta no encontrada", "card_not_found")
    db.refresh(card)  # make sure we see the latest committed balances after acquiring the lock
    return card


def _check_card_usable(card: LoyaltyCard) -> None:
    if card.status != CardStatus.active:
        raise LoyaltyError(f"La tarjeta no está activa ({card.status.value})", "card_inactive")
    if card.expires_at and card.expires_at <= utcnow():
        raise LoyaltyError("La tarjeta ha caducado", "card_expired")
    if card.customer.status == CustomerStatus.blocked:
        raise LoyaltyError("El cliente está bloqueado", "customer_blocked")


def _replay(db: Session, card_id: uuid.UUID, key: str | None) -> OperationResult | None:
    if not key:
        return None
    tx = db.scalar(select(LoyaltyTransaction).where(LoyaltyTransaction.idempotency_key == key))
    if not tx:
        return None
    if tx.card_id != card_id:
        raise Conflict("Clave de idempotencia reutilizada para otra tarjeta", "idempotency_mismatch")
    card = db.get(LoyaltyCard, card_id)
    group = db.scalars(
        select(LoyaltyTransaction)
        .where(LoyaltyTransaction.card_id == card_id, LoyaltyTransaction.idempotency_key.like(f"{key}%"))
        .order_by(LoyaltyTransaction.created_at)
    ).all()
    return OperationResult(card=card, transactions=list(group), replayed=True)


def _ledger(
    db: Session,
    card: LoyaltyCard,
    tx_type: TxType,
    actor: Actor,
    *,
    stamps: int = 0,
    points: int = 0,
    reason: str | None = None,
    key: str | None = None,
    amount_cents: int | None = None,
    redemption: RewardRedemption | None = None,
    reverses: LoyaltyTransaction | None = None,
) -> LoyaltyTransaction:
    before_s, before_p = card.stamps_balance, card.points_balance
    after_s, after_p = before_s + stamps, before_p + points
    if after_s < 0 or after_p < 0:
        raise LoyaltyError("Saldo insuficiente para esta operación", "insufficient_balance")
    card.stamps_balance, card.points_balance = after_s, after_p
    if stamps > 0 and tx_type in (TxType.stamp_added, TxType.welcome_bonus):
        card.lifetime_stamps += stamps
    if points > 0 and tx_type in (TxType.points_added, TxType.welcome_bonus):
        card.lifetime_points += points
    card.version += 1
    card.last_activity_at = utcnow()
    tx = LoyaltyTransaction(
        tenant_id=card.tenant_id,
        business_id=card.business_id,
        card_id=card.id,
        customer_id=card.customer_id,
        employee_id=actor.employee_id,
        actor_user_id=actor.user_id,
        type=tx_type,
        stamps_delta=stamps,
        points_delta=points,
        stamps_before=before_s,
        stamps_after=after_s,
        points_before=before_p,
        points_after=after_p,
        amount_cents=amount_cents,
        reward_redemption_id=redemption.id if redemption else None,
        reverses_id=reverses.id if reverses else None,
        reason=reason,
        source=actor.source,
        idempotency_key=key,
        ip=actor.ip,
    )
    db.add(tx)
    db.flush()
    return tx


def _check_accumulation(db: Session, card: LoyaltyCard, program: LoyaltyProgram, units: int, actor: Actor) -> None:
    rules = program.accumulation_rules or {}
    max_op = int(rules.get("max_per_operation") or 5)
    if units < 1:
        raise LoyaltyError("La cantidad debe ser al menos 1")
    if units > max_op:
        raise LoyaltyError(f"Máximo {max_op} por operación", "max_per_operation")
    if actor.source == "automation":
        return
    cooldown = int(rules.get("cooldown_minutes") or 0)
    if cooldown and card.last_stamp_at and utcnow() - card.last_stamp_at < timedelta(minutes=cooldown):
        wait = cooldown - int((utcnow() - card.last_stamp_at).total_seconds() // 60)
        raise LoyaltyError(
            f"Esta tarjeta ya recibió un sello hace poco. Espera {max(wait, 1)} min para añadir otro.", "cooldown"
        )
    max_day = rules.get("max_per_day")
    if max_day:
        since = utcnow() - timedelta(hours=24)
        given = db.scalar(
            select(func.coalesce(func.sum(LoyaltyTransaction.stamps_delta), 0)).where(
                LoyaltyTransaction.card_id == card.id,
                LoyaltyTransaction.type == TxType.stamp_added,
                LoyaltyTransaction.created_at >= since,
            )
        )
        if given + units > int(max_day):
            raise LoyaltyError(f"Límite de {max_day} sellos en 24 horas alcanzado para esta tarjeta", "max_per_day")


def _record_visit(db: Session, card: LoyaltyCard, actor: Actor, tx: LoyaltyTransaction) -> None:
    db.add(Visit(tenant_id=card.tenant_id, business_id=card.business_id, customer_id=card.customer_id,
                 card_id=card.id, employee_id=actor.employee_id, transaction_id=tx.id))
    customer = card.customer
    customer.visits_count += 1
    customer.last_visit_at = utcnow()


def _threshold_reward(program: LoyaltyProgram) -> Reward | None:
    active = [r for r in program.rewards if r.is_active and r.kind == "standard"]
    return active[0] if active else None


def _unlock_threshold_rewards(db: Session, card: LoyaltyCard, program: LoyaltyProgram, actor: Actor,
                              result: OperationResult) -> None:
    """Stamp/visit programs: every `stamps_required` stamps become one available reward."""
    if program.type in STAMP_TYPES:
        required = program.stamps_required or 0
        carry = (program.redemption_rules or {}).get("carry_over_extra_stamps", True)
        reward = _threshold_reward(program)
        while required and card.stamps_balance >= required:
            consume = required if carry else card.stamps_balance
            redemption = _new_redemption(db, card, program, reward, "threshold")
            tx = _ledger(db, card, TxType.reward_unlocked, actor, stamps=-consume, redemption=redemption,
                         reason=f"Recompensa desbloqueada: {redemption.reward_name}",
                         key=_subkey(result, "unlock"))
            result.transactions.append(tx)
            result.unlocked.append(redemption)
            result.events.append(_event("reward_unlocked", card, redemption_id=str(redemption.id)))
    elif program.type == ProgramType.goal and program.spend_goal_cents:
        reward = _threshold_reward(program)
        while card.spend_total_cents >= program.spend_goal_cents:
            card.spend_total_cents -= program.spend_goal_cents
            redemption = _new_redemption(db, card, program, reward, "threshold")
            tx = _ledger(db, card, TxType.reward_unlocked, actor, redemption=redemption,
                         reason=f"Objetivo alcanzado: {redemption.reward_name}", key=_subkey(result, "unlock"))
            result.transactions.append(tx)
            result.unlocked.append(redemption)
            result.events.append(_event("reward_unlocked", card, redemption_id=str(redemption.id)))


def _subkey(result: OperationResult, suffix: str) -> str | None:
    base = next((t.idempotency_key for t in result.transactions if t.idempotency_key), None)
    if not base:
        return None
    return f"{base}:{suffix}:{len(result.transactions)}"


def _new_redemption(db: Session, card: LoyaltyCard, program: LoyaltyProgram, reward: Reward | None,
                    source: str) -> RewardRedemption:
    r = RewardRedemption(
        tenant_id=card.tenant_id,
        business_id=card.business_id,
        card_id=card.id,
        customer_id=card.customer_id,
        reward_id=reward.id if reward else None,
        reward_name=(reward.name if reward else program.reward_description) or "Recompensa",
        status=RedemptionStatus.available,
        expires_at=utcnow() + timedelta(days=program.reward_expiry_days) if program.reward_expiry_days else None,
        source=source,
    )
    db.add(r)
    db.flush()
    return r


# ---------------------------------------------------------------- operations
def add_stamps(db: Session, card_id: uuid.UUID, actor: Actor, *, quantity: int = 1,
               idempotency_key: str | None = None, reason: str | None = None) -> OperationResult:
    if (replay := _replay(db, card_id, idempotency_key)) is not None:
        return replay
    card = _lock_card(db, card_id)
    if (replay := _replay(db, card_id, idempotency_key)) is not None:  # re-check under lock
        return replay
    program = card.program
    if program.type not in STAMP_TYPES:
        raise LoyaltyError("Este programa funciona con puntos, no con sellos", "wrong_program_type")
    if not program.is_active:
        raise LoyaltyError("El programa está desactivado", "program_inactive")
    _check_card_usable(card)
    _check_accumulation(db, card, program, quantity, actor)

    tx_type = TxType.stamp_added
    tx = _ledger(db, card, tx_type, actor, stamps=quantity, reason=reason, key=idempotency_key)
    card.last_stamp_at = utcnow()
    _record_visit(db, card, actor, tx)
    result = OperationResult(card=card, transactions=[tx])
    result.events.append(_event("stamp_added", card, quantity=quantity))
    _unlock_threshold_rewards(db, card, program, actor, result)
    db.flush()
    return result


def add_points(db: Session, card_id: uuid.UUID, actor: Actor, *, points: int | None = None,
               amount_cents: int | None = None, idempotency_key: str | None = None,
               reason: str | None = None) -> OperationResult:
    """Points programs: fixed points per visit, explicit points, or points from amount spent.
    Goal programs: accumulate amount spent towards the goal."""
    if (replay := _replay(db, card_id, idempotency_key)) is not None:
        return replay
    card = _lock_card(db, card_id)
    if (replay := _replay(db, card_id, idempotency_key)) is not None:
        return replay
    program = card.program
    if program.type in STAMP_TYPES:
        raise LoyaltyError("Este programa funciona con sellos", "wrong_program_type")
    if not program.is_active:
        raise LoyaltyError("El programa está desactivado", "program_inactive")
    _check_card_usable(card)
    if amount_cents is not None and amount_cents <= 0:
        raise LoyaltyError("El importe debe ser positivo")
    if amount_cents is not None and amount_cents > 10_000_00:
        raise LoyaltyError("Importe demasiado alto para una sola operación", "amount_too_high")

    if program.type == ProgramType.goal:
        if amount_cents is None:
            raise LoyaltyError("Indica el importe de la compra", "amount_required")
        pts = 0
    elif points is not None:
        pts = points
    elif amount_cents is not None and program.points_per_currency_unit:
        pts = (amount_cents * program.points_per_currency_unit) // 100
    elif program.points_per_visit:
        pts = program.points_per_visit
    else:
        raise LoyaltyError("Indica los puntos o el importe", "points_required")
    max_points = int((program.accumulation_rules or {}).get("max_points_per_operation") or 100_000)
    if pts < 0 or pts > max_points:
        raise LoyaltyError(f"Los puntos deben estar entre 0 y {max_points}", "invalid_points")
    _check_cooldown_only(card, program, actor)

    tx = _ledger(db, card, TxType.points_added if pts or program.type != ProgramType.goal else TxType.visit_registered,
                 actor, points=pts, reason=reason, key=idempotency_key, amount_cents=amount_cents)
    if amount_cents:
        card.spend_total_cents += amount_cents if program.type == ProgramType.goal else 0
    card.last_stamp_at = utcnow()
    _record_visit(db, card, actor, tx)
    result = OperationResult(card=card, transactions=[tx])
    result.events.append(_event("points_added", card, points=pts))
    _unlock_threshold_rewards(db, card, program, actor, result)
    db.flush()
    return result


def _check_cooldown_only(card: LoyaltyCard, program: LoyaltyProgram, actor: Actor) -> None:
    cooldown = int((program.accumulation_rules or {}).get("cooldown_minutes") or 0)
    if actor.source != "automation" and cooldown and card.last_stamp_at and \
            utcnow() - card.last_stamp_at < timedelta(minutes=cooldown):
        raise LoyaltyError("Esta tarjeta ya registró una operación hace poco. Espera unos minutos.", "cooldown")


def redeem(db: Session, card_id: uuid.UUID, actor: Actor, *, redemption_id: uuid.UUID | None = None,
           reward_id: uuid.UUID | None = None, idempotency_key: str | None = None) -> OperationResult:
    if (replay := _replay(db, card_id, idempotency_key)) is not None:
        return replay
    card = _lock_card(db, card_id)
    if (replay := _replay(db, card_id, idempotency_key)) is not None:
        return replay
    _check_card_usable(card)
    program = card.program

    if redemption_id:  # threshold reward instance (stamps / visits / goal)
        red = db.scalar(select(RewardRedemption).where(RewardRedemption.id == redemption_id).with_for_update())
        if not red or red.card_id != card.id:
            raise NotFound("Recompensa no encontrada en esta tarjeta")
        if red.status != RedemptionStatus.available:
            raise LoyaltyError(f"La recompensa ya no está disponible ({red.status.value})", "reward_unavailable")
        if red.expires_at and red.expires_at <= utcnow():
            raise LoyaltyError("La recompensa ha caducado", "reward_expired")
        red.status = RedemptionStatus.redeemed
        red.redeemed_at = utcnow()
        red.redeemed_by_employee_id = actor.employee_id
        tx = _ledger(db, card, TxType.reward_redeemed, actor, redemption=red,
                     reason=f"Canje: {red.reward_name}", key=idempotency_key)
    elif reward_id:  # points catalogue reward
        reward = db.get(Reward, reward_id)
        if not reward or reward.program_id != program.id or not reward.is_active:
            raise NotFound("Recompensa no encontrada")
        if program.type in STAMP_TYPES:
            raise LoyaltyError("En programas de sellos se canjea una recompensa desbloqueada", "wrong_program_type")
        if card.points_balance < reward.cost:
            raise LoyaltyError(f"Faltan {reward.cost - card.points_balance} puntos para esta recompensa",
                               "insufficient_balance")
        red = RewardRedemption(
            tenant_id=card.tenant_id, business_id=card.business_id, card_id=card.id, customer_id=card.customer_id,
            reward_id=reward.id, reward_name=reward.name, status=RedemptionStatus.redeemed,
            redeemed_at=utcnow(), redeemed_by_employee_id=actor.employee_id, source="catalogue",
        )
        db.add(red)
        db.flush()
        tx = _ledger(db, card, TxType.reward_redeemed, actor, points=-reward.cost, redemption=red,
                     reason=f"Canje: {reward.name}", key=idempotency_key)
    else:
        raise LoyaltyError("Indica la recompensa a canjear")
    card.rewards_redeemed += 1
    result = OperationResult(card=card, transactions=[tx], redeemed=red)
    result.events.append(_event("reward_redeemed", card, redemption_id=str(red.id)))
    db.flush()
    return result


def correct(db: Session, tx_id: uuid.UUID, actor: Actor, reason: str,
            idempotency_key: str | None = None) -> OperationResult:
    """Authorised correction: reverse a stamp/points entry with a new, linked ledger entry."""
    if not reason or len(reason.strip()) < 3:
        raise LoyaltyError("Indica el motivo de la corrección", "reason_required")
    original = db.get(LoyaltyTransaction, tx_id)
    if not original:
        raise NotFound("Operación no encontrada")
    if original.type not in (TxType.stamp_added, TxType.points_added, TxType.welcome_bonus):
        raise LoyaltyError("Solo se pueden corregir sellos o puntos añadidos", "not_correctable")
    if (replay := _replay(db, original.card_id, idempotency_key)) is not None:
        return replay
    card = _lock_card(db, original.card_id)
    already = db.scalar(select(LoyaltyTransaction.id).where(LoyaltyTransaction.reverses_id == original.id))
    if already:
        raise Conflict("Esta operación ya fue corregida", "already_corrected")
    if original.stamps_delta and card.stamps_balance < original.stamps_delta:
        raise LoyaltyError(
            "No se puede retirar: esos sellos ya se convirtieron en una recompensa. Cancela la recompensa primero.",
            "balance_consumed")
    if original.points_delta and card.points_balance < original.points_delta:
        raise LoyaltyError("No se puede retirar: el cliente ya gastó esos puntos.", "balance_consumed")
    tx_type = TxType.stamp_removed if original.stamps_delta else TxType.points_deducted
    tx = _ledger(db, card, tx_type, actor, stamps=-original.stamps_delta, points=-original.points_delta,
                 reason=reason.strip(), key=idempotency_key, reverses=original)
    result = OperationResult(card=card, transactions=[tx])
    result.events.append(_event("balance_corrected", card))
    db.flush()
    return result


def cancel_reward(db: Session, redemption_id: uuid.UUID, actor: Actor, reason: str) -> OperationResult:
    """Cancel an available reward (e.g. unlocked by mistake) and give the stamps back."""
    if not reason or len(reason.strip()) < 3:
        raise LoyaltyError("Indica el motivo", "reason_required")
    red = db.get(RewardRedemption, redemption_id)
    if not red:
        raise NotFound("Recompensa no encontrada")
    card = _lock_card(db, red.card_id)
    db.refresh(red)
    if red.status != RedemptionStatus.available:
        raise LoyaltyError("Solo se pueden cancelar recompensas disponibles", "reward_unavailable")
    unlock_tx = db.scalar(select(LoyaltyTransaction).where(
        LoyaltyTransaction.reward_redemption_id == red.id, LoyaltyTransaction.type == TxType.reward_unlocked))
    red.status = RedemptionStatus.cancelled
    stamps_back = -unlock_tx.stamps_delta if unlock_tx else 0
    tx = _ledger(db, card, TxType.correction, actor, stamps=stamps_back, redemption=red,
                 reason=f"Recompensa cancelada: {reason.strip()}", reverses=unlock_tx)
    db.flush()
    return OperationResult(card=card, transactions=[tx], events=[_event("balance_corrected", card)])


def expire_due_rewards(db: Session, limit: int = 500) -> int:
    """Periodic job (runs with RLS bypass): mark expired rewards and log them in the ledger."""
    due = db.scalars(
        select(RewardRedemption)
        .where(RewardRedemption.status == RedemptionStatus.available, RewardRedemption.expires_at <= utcnow())
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    actor = Actor.system("system")
    for red in due:
        card = _lock_card(db, red.card_id)
        red.status = RedemptionStatus.expired
        _ledger(db, card, TxType.reward_expired, actor, redemption=red,
                reason=f"Recompensa caducada: {red.reward_name}", key=f"expire:{red.id}")
    db.flush()
    return len(due)


# ---------------------------------------------------------------- read model
def available_rewards(db: Session, card: LoyaltyCard) -> list[RewardRedemption]:
    return list(db.scalars(
        select(RewardRedemption)
        .where(RewardRedemption.card_id == card.id, RewardRedemption.status == RedemptionStatus.available)
        .order_by(RewardRedemption.unlocked_at)
    ))


def card_summary(db: Session, card: LoyaltyCard) -> dict:
    program = card.program
    available = available_rewards(db, card)
    affordable = []
    if program.type in POINT_TYPES:
        affordable = [
            {"id": str(r.id), "name": r.name, "cost": r.cost}
            for r in program.rewards if r.is_active and r.cost <= card.points_balance
        ]
    return {
        "card_id": str(card.id),
        "serial": card.serial,
        "status": card.status.value,
        "customer": {
            "id": str(card.customer.id),
            "name": card.customer.name,
            "visits_count": card.customer.visits_count,
            "last_visit_at": card.customer.last_visit_at.isoformat() if card.customer.last_visit_at else None,
        },
        "program": {
            "id": str(program.id), "name": program.name, "type": program.type.value,
            "stamps_required": program.stamps_required, "spend_goal_cents": program.spend_goal_cents,
        },
        "stamps_balance": card.stamps_balance,
        "points_balance": card.points_balance,
        "spend_total_cents": card.spend_total_cents,
        "stamps_remaining": max((program.stamps_required or 0) - card.stamps_balance, 0)
        if program.type in STAMP_TYPES else None,
        "available_rewards": [
            {"id": str(r.id), "name": r.reward_name,
             "expires_at": r.expires_at.isoformat() if r.expires_at else None}
            for r in available
        ],
        "affordable_rewards": affordable,
        "expires_at": card.expires_at.isoformat() if card.expires_at else None,
        "version": card.version,
    }


def ensure_same_business(card: LoyaltyCard, business_id: uuid.UUID) -> None:
    if card.business_id != business_id:
        raise Forbidden("La tarjeta pertenece a otro establecimiento", "other_business")
