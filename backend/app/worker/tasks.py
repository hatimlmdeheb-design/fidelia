"""Celery tasks. Each task opens its own DB session and sets the RLS context explicitly."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.db import SessionLocal, set_rls
from app.models import Campaign, CampaignStatus, LoyaltyCard, OutboxEvent, Tenant, TenantStatus, WalletPass
from app.worker.celery_app import celery_app

log = logging.getLogger("app.worker")
MAX_EVENT_ATTEMPTS = 5


# ---------------------------------------------------------------- outbox
@celery_app.task(name="app.worker.tasks.drain_outbox")
def drain_outbox(limit: int = 200) -> int:
    processed = 0
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        rows = db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.processed_at.is_(None), OutboxEvent.available_at <= datetime.now(UTC),
                   OutboxEvent.attempts < MAX_EVENT_ATTEMPTS)
            .order_by(OutboxEvent.id).limit(limit).with_for_update(skip_locked=True)
        ).all()
        for ev in rows:
            ev.attempts += 1
            try:
                with db.begin_nested():
                    _handle(db, ev)
                ev.processed_at = datetime.now(UTC)
                ev.last_error = None
            except Exception as exc:
                log.exception("event handler failed", extra={"event_id": ev.id})
                ev.last_error = str(exc)[:500]
                ev.available_at = datetime.now(UTC) + timedelta(seconds=30 * 2 ** ev.attempts)  # backoff
            set_rls(db, bypass=True)
            processed += 1
        db.commit()
    return processed


def _handle(db, ev: OutboxEvent) -> None:
    from app.services import automation

    payload = ev.payload
    if payload.get("tenant_id"):
        set_rls(db, tenant_id=uuid.UUID(payload["tenant_id"]))
    if payload.get("card_id") and ev.type in {"stamp_added", "points_added", "reward_unlocked", "reward_redeemed",
                                              "balance_corrected", "card_updated", "card_issued"}:
        if ev.type != "card_issued":
            sync_card_wallets.delay(payload["card_id"], payload["tenant_id"])
    automation.handle_event(db, payload, ev.id)


@celery_app.task(name="app.worker.tasks.process_event")
def process_event(_event: dict) -> int:  # kept for compatibility: events go through the outbox
    return drain_outbox()


# ---------------------------------------------------------------- wallets
@celery_app.task(name="app.worker.tasks.sync_card_wallets", bind=True, max_retries=5, default_retry_delay=60)
def sync_card_wallets(self, card_id: str, tenant_id: str) -> dict:
    from app.services.wallet import apple, google

    out = {}
    with SessionLocal() as db:
        set_rls(db, tenant_id=uuid.UUID(tenant_id))
        card = db.get(LoyaltyCard, uuid.UUID(card_id))
        if not card:
            return {"missing": True}
        for wp in db.scalars(select(WalletPass).where(WalletPass.card_id == card.id)):
            try:
                if wp.platform == "apple":
                    out["apple"] = apple.push_update(db, wp)
                elif wp.platform == "google":
                    out["google"] = google.push_update(db, wp, card)
            except Exception as exc:
                wp.last_error = str(exc)[:500]
                db.commit()
                raise self.retry(exc=exc)
        db.commit()
    return out


# ---------------------------------------------------------------- rewards
@celery_app.task(name="app.worker.tasks.expire_rewards")
def expire_rewards() -> int:
    from app.services import loyalty_engine

    with SessionLocal() as db:
        set_rls(db, bypass=True)
        n = loyalty_engine.expire_due_rewards(db)
        db.commit()
    return n


# ---------------------------------------------------------------- campaigns
@celery_app.task(name="app.worker.tasks.send_campaign_batch", bind=True, max_retries=3)
def send_campaign_batch(self, campaign_id: str, tenant_id: str) -> int:
    from app.services import campaigns

    with SessionLocal() as db:
        set_rls(db, tenant_id=uuid.UUID(tenant_id))
        n = campaigns.send_batch(db, uuid.UUID(campaign_id))
        db.commit()
    if n:
        send_campaign_batch.apply_async((campaign_id, tenant_id), countdown=0 if celery_app.conf.task_always_eager else 2)
    return n


@celery_app.task(name="app.worker.tasks.dispatch_scheduled_campaigns")
def dispatch_scheduled_campaigns() -> int:
    from app.services import campaigns

    started = 0
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        due = db.scalars(select(Campaign).where(Campaign.status == CampaignStatus.scheduled,
                                                Campaign.scheduled_at <= datetime.now(UTC))
                         .with_for_update(skip_locked=True)).all()
        for c in due:
            tenant = db.get(Tenant, c.tenant_id)
            try:
                with db.begin_nested():
                    campaigns.launch(db, tenant, c)
                started += 1
            except Exception as exc:
                c.status = CampaignStatus.failed
                c.error = str(exc)[:500]
        db.commit()
        for c in due:
            if c.status == CampaignStatus.sending:
                send_campaign_batch.delay(str(c.id), str(c.tenant_id))
    return started


# ---------------------------------------------------------------- automations
@celery_app.task(name="app.worker.tasks.run_daily_automations")
def run_daily_automations() -> int:
    from app.services import automation

    with SessionLocal() as db:
        set_rls(db, bypass=True)
        tenant_ids = db.scalars(select(Tenant.id).where(Tenant.status == TenantStatus.active)).all()
    for tid in tenant_ids:
        with SessionLocal() as db:
            try:
                automation.run_daily_for_tenant(db, tid)
                db.commit()
            except Exception:
                log.exception("daily automations failed", extra={"tenant_id": str(tid)})
                db.rollback()
    return len(tenant_ids)


# ---------------------------------------------------------------- usage alerts
@celery_app.task(name="app.worker.tasks.check_usage_alerts")
def check_usage_alerts() -> int:
    from app.services import usage

    with SessionLocal() as db:
        set_rls(db, bypass=True)
        n = usage.check_alerts(db)
        db.commit()
    return n


# ---------------------------------------------------------------- tenant purge
PURGE_AFTER_DAYS = 30


@celery_app.task(name="app.worker.tasks.purge_deleted_tenants")
def purge_deleted_tenants() -> int:
    """Hard-delete tenants whose deletion was requested more than PURGE_AFTER_DAYS ago."""
    from app.services.audit import Actor, audit

    purged = 0
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        due = db.scalars(select(Tenant).where(
            Tenant.deletion_requested_at.is_not(None),
            Tenant.deletion_requested_at <= datetime.now(UTC) - timedelta(days=PURGE_AFTER_DAYS))).all()
        for t in due:
            db.execute(text("select set_config('app.allow_purge', 'on', true)"))
            audit(db, "tenant.purged", Actor.system(), entity_type="tenant", entity_id=t.id, data={"name": t.name})
            db.delete(t)
            purged += 1
        db.commit()
    return purged
