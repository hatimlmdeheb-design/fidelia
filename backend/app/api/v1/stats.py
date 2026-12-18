"""Business dashboard. Only real aggregates: if there is no data, series are empty / null."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, text

from app.api.deps import Ctx, require
from app.models import (
    Campaign,
    CampaignRecipient,
    Customer,
    CustomerStatus,
    LoyaltyTransaction,
    RedemptionStatus,
    RewardRedemption,
    TxType,
    Visit,
)
from app.services import plans

router = APIRouter(prefix="/stats", tags=["stats"])
GRAINS = {"day": 1, "week": 7, "month": 30, "year": 365}


def _kpis(ctx: Ctx, start: datetime, end: datetime) -> dict:
    db, bid = ctx.db, ctx.business_id
    in_range = lambda col: (col >= start) & (col < end)  # noqa: E731
    new_customers = db.scalar(select(func.count()).select_from(Customer).where(
        Customer.business_id == bid, in_range(Customer.created_at)))
    visits = db.scalar(select(func.count()).select_from(Visit).where(Visit.business_id == bid, in_range(Visit.created_at)))
    active = db.scalar(select(func.count(func.distinct(Visit.customer_id))).where(
        Visit.business_id == bid, in_range(Visit.created_at)))
    stamps = db.scalar(select(func.coalesce(func.sum(LoyaltyTransaction.stamps_delta), 0)).where(
        LoyaltyTransaction.business_id == bid, LoyaltyTransaction.type == TxType.stamp_added,
        in_range(LoyaltyTransaction.created_at)))
    points = db.scalar(select(func.coalesce(func.sum(LoyaltyTransaction.points_delta), 0)).where(
        LoyaltyTransaction.business_id == bid, LoyaltyTransaction.type == TxType.points_added,
        in_range(LoyaltyTransaction.created_at)))
    unlocked = db.scalar(select(func.count()).select_from(RewardRedemption).where(
        RewardRedemption.business_id == bid, in_range(RewardRedemption.unlocked_at)))
    redeemed = db.scalar(select(func.count()).select_from(RewardRedemption).where(
        RewardRedemption.business_id == bid, RewardRedemption.status == RedemptionStatus.redeemed,
        in_range(RewardRedemption.redeemed_at)))
    # recovered = visited in range after > 30 days without visiting
    recovered = db.scalar(text("""
        SELECT count(DISTINCT v.customer_id) FROM visits v
        WHERE v.business_id = :bid AND v.created_at >= :s AND v.created_at < :e
          AND EXISTS (SELECT 1 FROM visits p WHERE p.customer_id = v.customer_id AND p.created_at < v.created_at)
          AND NOT EXISTS (SELECT 1 FROM visits p WHERE p.customer_id = v.customer_id
                          AND p.created_at < v.created_at AND p.created_at >= v.created_at - interval '30 days')
    """), {"bid": bid, "s": start, "e": end})
    return {
        "new_customers": new_customers, "visits": visits, "active_customers": active, "stamps_granted": stamps,
        "points_granted": points, "rewards_unlocked": unlocked, "rewards_redeemed": redeemed,
        "redemption_rate": round(redeemed / unlocked, 3) if unlocked else None,
        "visits_per_active_customer": round(visits / active, 2) if active else None,
        "recovered_customers": recovered,
    }


@router.get("/dashboard")
def dashboard(ctx: Ctx = Depends(require("stats.view")), period: str = Query("month", pattern="^(day|week|month|year)$")):
    now = datetime.now(UTC)
    span = timedelta(days=GRAINS[period])
    current = _kpis(ctx, now - span, now)
    previous = _kpis(ctx, now - 2 * span, now - span)
    total_customers = ctx.db.scalar(select(func.count()).select_from(Customer).where(
        Customer.business_id == ctx.business_id, Customer.status != CustomerStatus.erased))
    pending_rewards = ctx.db.scalar(select(func.count()).select_from(RewardRedemption).where(
        RewardRedemption.business_id == ctx.business_id, RewardRedemption.status == RedemptionStatus.available))
    return {"period": period, "current": current, "previous": previous, "total_customers": total_customers,
            "pending_rewards": pending_rewards,
            "advanced": plans.has_feature(ctx.db, ctx.tenant, "advanced_stats")}


@router.get("/series")
def series(ctx: Ctx = Depends(require("stats.view")), grain: str = Query("day", pattern="^(day|week|month)$"),
           days: int = Query(30, ge=7, le=730)):
    """Time series of visits, new customers, stamps and redemptions bucketed by day/week/month."""
    if days > 90 and not plans.has_feature(ctx.db, ctx.tenant, "advanced_stats"):
        days = 90
    tz = ctx.business.timezone
    sql = text(f"""
        WITH buckets AS (
            SELECT generate_series(date_trunc(:g, (now() AT TIME ZONE :tz) - make_interval(days => :d)),
                                   date_trunc(:g, now() AT TIME ZONE :tz), ('1 ' || :g)::interval) AS b)
        SELECT b,
          (SELECT count(*) FROM visits v WHERE v.business_id = :bid
             AND date_trunc(:g, v.created_at AT TIME ZONE :tz) = b) AS visits,
          (SELECT count(*) FROM customers c WHERE c.business_id = :bid
             AND date_trunc(:g, c.created_at AT TIME ZONE :tz) = b) AS new_customers,
          (SELECT coalesce(sum(t.stamps_delta), 0) FROM loyalty_transactions t WHERE t.business_id = :bid
             AND t.type = 'stamp_added' AND date_trunc(:g, t.created_at AT TIME ZONE :tz) = b) AS stamps,
          (SELECT count(*) FROM reward_redemptions r WHERE r.business_id = :bid AND r.status = 'redeemed'
             AND date_trunc(:g, r.redeemed_at AT TIME ZONE :tz) = b) AS redeemed
        FROM buckets ORDER BY b
    """)
    rows = ctx.db.execute(sql, {"g": grain, "tz": tz, "d": days, "bid": ctx.business_id}).all()
    return {"grain": grain, "points": [{"date": r.b.date().isoformat(), "visits": r.visits,
                                        "new_customers": r.new_customers, "stamps": int(r.stamps),
                                        "redeemed": r.redeemed} for r in rows]}


@router.get("/campaigns")
def campaign_performance(ctx: Ctx = Depends(require("stats.view"))):
    rows = ctx.db.execute(
        select(Campaign.id, Campaign.name, Campaign.channel, Campaign.finished_at, CampaignRecipient.status,
               func.count())
        .join(CampaignRecipient, CampaignRecipient.campaign_id == Campaign.id)
        .where(Campaign.business_id == ctx.business_id)
        .group_by(Campaign.id, Campaign.name, Campaign.channel, Campaign.finished_at, CampaignRecipient.status)
        .order_by(Campaign.finished_at.desc().nulls_last())).all()
    out: dict = {}
    for cid, name, channel, finished, status, n in rows:
        out.setdefault(cid, {"id": cid, "name": name, "channel": channel, "finished_at": finished, "counts": {}})
        out[cid]["counts"][status] = n
    return list(out.values())[:20]
