"""Superadmin operations: health, integrations status, costs & profitability, notifications."""

import os
import time
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from app.api.deps import Ctx, platform_ctx
from app.core.config import settings
from app.core.errors import NotFound
from app.core.ratelimit import get_redis
from app.models import (
    AutomationExecution,
    Campaign,
    CampaignStatus,
    InfraCost,
    Notification,
    OutboxEvent,
    ProviderPrice,
    WalletPass,
)
from app.services import usage
from app.services.audit import audit
from app.services.messaging.providers import provider_status
from app.services.wallet.status import configuration as wallet_configuration

router = APIRouter(prefix="/platform", tags=["platform-ops"])


@router.get("/health")
def health(ctx: Ctx = Depends(platform_ctx)):
    db = ctx.db
    out: dict = {"checked_at": datetime.now(UTC).isoformat()}
    t0 = time.perf_counter()
    try:
        db.execute(text("select 1"))
        out["postgres"] = {"ok": True, "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                           "connections": db.scalar(text("select count(*) from pg_stat_activity where datname = current_database()")),
                           "size_mb": round(db.scalar(text("select pg_database_size(current_database())")) / 1048576, 1)}
    except Exception as exc:
        out["postgres"] = {"ok": False, "error": str(exc)[:200]}
    try:
        t0 = time.perf_counter()
        r = get_redis()
        r.ping()
        info = r.info("memory")
        queues = {q: r.llen(q) for q in ("default", "messaging", "wallet")}
        out["redis"] = {"ok": True, "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                        "used_memory_mb": round(info.get("used_memory", 0) / 1048576, 1), "queues": queues}
    except Exception as exc:
        out["redis"] = {"ok": False, "error": str(exc)[:200]}
    since = datetime.now(UTC) - timedelta(hours=24)
    out["outbox"] = {
        "pending": db.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.processed_at.is_(None))),
        "failing": db.scalar(select(func.count()).select_from(OutboxEvent).where(
            OutboxEvent.processed_at.is_(None), OutboxEvent.attempts > 0)),
        "oldest_pending": db.scalar(select(func.min(OutboxEvent.created_at)).where(OutboxEvent.processed_at.is_(None))),
    }
    out["automations_failed_24h"] = db.scalar(select(func.count()).select_from(AutomationExecution).where(
        AutomationExecution.status == "failed", AutomationExecution.created_at >= since))
    out["campaigns"] = {s.value: n for s, n in db.execute(
        select(Campaign.status, func.count()).where(Campaign.status.in_(
            [CampaignStatus.scheduled, CampaignStatus.sending, CampaignStatus.failed])).group_by(Campaign.status))}
    out["wallet_errors"] = db.scalar(select(func.count()).select_from(WalletPass).where(WalletPass.last_error.is_not(None)))
    try:
        out["slow_queries"] = [dict(r._mapping) for r in db.execute(text(
            "select left(query, 160) as query, calls, round(mean_exec_time::numeric, 1) as mean_ms "
            "from pg_stat_statements order by mean_exec_time desc limit 10"))]
    except Exception:
        db.rollback()
        from app.core.db import set_rls
        set_rls(db, bypass=True)
        out["slow_queries"] = None  # extension pg_stat_statements not enabled
    try:
        load1, load5, _ = os.getloadavg()
        with open("/proc/meminfo") as f:
            mem = {line.split(":")[0]: int(line.split()[1]) for line in f if ":" in line}
        out["host"] = {"load1": load1, "load5": load5, "cpus": os.cpu_count(),
                       "mem_total_mb": mem.get("MemTotal", 0) // 1024,
                       "mem_available_mb": mem.get("MemAvailable", 0) // 1024}
    except OSError:
        out["host"] = None
    out["integrations"] = integrations_status()
    return out


def integrations_status() -> dict:
    return {
        **wallet_configuration(),
        **{f"messaging_{k}": v for k, v in provider_status().items()},
        "stripe": {"configured": bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_WEBHOOK_SECRET),
                   "missing": [k for k in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET") if not getattr(settings, k)]},
        "ai": {"configured": bool(settings.AI_API_KEY), "provider": settings.AI_PROVIDER, "model": settings.AI_MODEL,
               "missing": [] if settings.AI_API_KEY else ["AI_API_KEY"]},
    }


@router.get("/integrations")
def integrations(ctx: Ctx = Depends(platform_ctx)):
    return integrations_status()


# ---------------------------------------------------------------- costs
@router.get("/costs")
def costs(ctx: Ctx = Depends(platform_ctx), period: str | None = None):
    data = usage.profitability(ctx.db, period)
    data["prices"] = [{"id": p.id, "provider": p.provider, "metric": p.metric, "country": p.country,
                       "unit_cost_micros": p.unit_cost_micros, "currency": p.currency,
                       "effective_from": p.effective_from, "notes": p.notes}
                      for p in ctx.db.scalars(select(ProviderPrice).order_by(ProviderPrice.metric,
                                                                             ProviderPrice.effective_from.desc()))]
    data["infra"] = [{"id": i.id, "item": i.item, "amount_cents": i.amount_cents}
                     for i in ctx.db.scalars(select(InfraCost).where(InfraCost.period == data["period"]))]
    configured = {p["metric"] for p in data["prices"]}
    data["missing_prices"] = sorted({"email_sent", "sms_sent", "whatsapp_sent"} - configured)
    return data


class PriceIn(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    metric: str = Field(pattern="^(email_sent|sms_sent|whatsapp_sent|ai_input_1k|ai_output_1k)$")
    country: str = Field("*", min_length=1, max_length=2)
    unit_cost_micros: int = Field(ge=0)
    currency: str = "EUR"
    notes: str | None = None


@router.post("/costs/prices", status_code=201)
def add_price(body: PriceIn, ctx: Ctx = Depends(platform_ctx)):
    p = ProviderPrice(**body.model_dump())
    ctx.db.add(p)
    audit(ctx.db, "platform.price_added", ctx.actor(), entity_type="provider_price", data=body.model_dump())
    ctx.db.commit()
    return {"id": p.id}


class InfraIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-\d{2}$")
    item: str = Field(min_length=1, max_length=120)
    amount_cents: int = Field(ge=0)


@router.put("/costs/infra")
def set_infra_cost(body: InfraIn, ctx: Ctx = Depends(platform_ctx)):
    row = ctx.db.scalar(select(InfraCost).where(InfraCost.period == body.period, InfraCost.item == body.item))
    if row:
        row.amount_cents = body.amount_cents
    else:
        ctx.db.add(InfraCost(**body.model_dump()))
    audit(ctx.db, "platform.infra_cost_set", ctx.actor(), entity_type="infra_cost", data=body.model_dump())
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- notifications
@router.get("/notifications")
def platform_notifications(ctx: Ctx = Depends(platform_ctx)):
    rows = ctx.db.scalars(select(Notification).where(Notification.audience == "platform")
                          .order_by(Notification.created_at.desc()).limit(50)).all()
    return [{"id": n.id, "kind": n.kind, "severity": n.severity, "title": n.title, "body": n.body,
             "read_at": n.read_at, "created_at": n.created_at} for n in rows]


@router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    n = ctx.db.get(Notification, notification_id)
    if not n:
        raise NotFound("Aviso no encontrado")
    n.read_at = datetime.now(UTC)
    ctx.db.commit()
    return {"ok": True}
