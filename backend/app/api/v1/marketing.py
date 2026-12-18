"""Marketing: segments, campaigns, templates, automations."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import Ctx, require
from app.core.errors import AppError, NotFound
from app.models import (
    AutomationExecution,
    AutomationRule,
    Campaign,
    CampaignRecipient,
    CampaignStatus,
    Segment,
)
from app.services import automation, campaigns, plans
from app.services.audit import audit
from app.services.messaging.dispatch import VARIABLES
from app.services.messaging.providers import provider_status
from app.services.segments import customer_query

router = APIRouter(tags=["marketing"])


@router.get("/marketing/templates")
def templates(ctx: Ctx = Depends(require("campaigns.manage"))):
    return {"templates": [{"key": k, **v} for k, v in campaigns.TEMPLATES.items()], "variables": list(VARIABLES),
            "channels": provider_status()}


# ---------------------------------------------------------------- segments
class SegmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    rules: dict


@router.get("/segments")
def list_segments(ctx: Ctx = Depends(require("campaigns.manage"))):
    out = []
    for s in ctx.db.scalars(select(Segment).where(Segment.business_id == ctx.business_id).order_by(Segment.name)):
        n = ctx.db.scalar(select(func.count()).select_from(customer_query(ctx.business_id, s.rules).subquery()))
        out.append({"id": s.id, "name": s.name, "rules": s.rules, "size": n})
    return out


@router.post("/segments", status_code=201)
def create_segment(body: SegmentIn, ctx: Ctx = Depends(require("campaigns.manage"))):
    plans.require_feature(ctx.db, ctx.tenant, "segmentation", "La segmentación")
    ctx.db.scalar(select(func.count()).select_from(customer_query(ctx.business_id, body.rules).subquery()))  # validate
    s = Segment(tenant_id=ctx.tenant_id, business_id=ctx.business_id, name=body.name, rules=body.rules)
    ctx.db.add(s)
    ctx.db.commit()
    return {"id": s.id}


@router.delete("/segments/{segment_id}", status_code=204)
def delete_segment(segment_id: uuid.UUID, ctx: Ctx = Depends(require("campaigns.manage"))):
    s = ctx.db.get(Segment, segment_id)
    if not s or s.business_id != ctx.business_id:
        raise NotFound("Segmento no encontrado")
    ctx.db.delete(s)
    ctx.db.commit()


# ---------------------------------------------------------------- campaigns
class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    channel: str = Field(pattern="^(email|sms|whatsapp)$")
    template_key: str | None = None
    subject: str | None = Field(None, max_length=200)
    body: str = Field(min_length=1, max_length=5000)
    whatsapp_template: dict | None = None
    variables: dict[str, str] = Field(default_factory=dict)
    segment_id: uuid.UUID | None = None
    audience: dict = Field(default_factory=lambda: {"filter": "all"})
    scheduled_at: datetime | None = None


def _campaign_out(c: Campaign) -> dict:
    return {"id": c.id, "name": c.name, "channel": c.channel, "template_key": c.template_key, "subject": c.subject,
            "body": c.body, "whatsapp_template": c.whatsapp_template, "variables": c.variables,
            "segment_id": c.segment_id, "audience": c.audience, "status": c.status, "scheduled_at": c.scheduled_at,
            "started_at": c.started_at, "finished_at": c.finished_at, "stats": c.stats, "error": c.error,
            "created_at": c.created_at}


@router.get("/campaigns")
def list_campaigns(ctx: Ctx = Depends(require("campaigns.manage")), page: int = Query(1, ge=1)):
    stmt = select(Campaign).where(Campaign.business_id == ctx.business_id)
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(stmt.order_by(Campaign.created_at.desc()).offset((page - 1) * 25).limit(25)).all()
    return {"items": [_campaign_out(c) for c in rows], "total": total}


@router.post("/campaigns", status_code=201)
def create_campaign(body: CampaignIn, ctx: Ctx = Depends(require("campaigns.manage"))):
    plans.require_feature(ctx.db, ctx.tenant, "marketing", "El marketing")
    if body.segment_id and not ctx.db.get(Segment, body.segment_id):
        raise NotFound("Segmento no encontrado")
    c = Campaign(tenant_id=ctx.tenant_id, business_id=ctx.business_id, created_by=ctx.user.id,
                 **body.model_dump(exclude={"scheduled_at"}))
    ctx.db.add(c)
    ctx.db.flush()
    audit(ctx.db, "campaign.created", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="campaign", entity_id=c.id)
    ctx.db.commit()
    return _campaign_out(c)


def _campaign(ctx: Ctx, cid: uuid.UUID) -> Campaign:
    c = ctx.db.get(Campaign, cid)
    if not c or c.business_id != ctx.business_id:
        raise NotFound("Campaña no encontrada")
    return c


@router.get("/campaigns/{campaign_id}")
def get_campaign(campaign_id: uuid.UUID, ctx: Ctx = Depends(require("campaigns.manage"))):
    c = _campaign(ctx, campaign_id)
    counts = dict(ctx.db.execute(select(CampaignRecipient.status, func.count())
                                 .where(CampaignRecipient.campaign_id == c.id)
                                 .group_by(CampaignRecipient.status)).all())
    errors = ctx.db.execute(select(CampaignRecipient.error, func.count()).where(
        CampaignRecipient.campaign_id == c.id, CampaignRecipient.status == "failed")
        .group_by(CampaignRecipient.error).limit(10)).all()
    return {**_campaign_out(c), "recipients": counts, "errors": [{"error": e, "count": n} for e, n in errors]}


@router.put("/campaigns/{campaign_id}")
def update_campaign(campaign_id: uuid.UUID, body: CampaignIn, ctx: Ctx = Depends(require("campaigns.manage"))):
    c = _campaign(ctx, campaign_id)
    if c.status not in (CampaignStatus.draft, CampaignStatus.scheduled):
        raise AppError("Solo se pueden editar borradores o campañas programadas", "campaign_state", 409)
    for k, v in body.model_dump(exclude={"scheduled_at"}).items():
        setattr(c, k, v)
    ctx.db.commit()
    return _campaign_out(c)


@router.post("/campaigns/{campaign_id}/preview")
def preview(campaign_id: uuid.UUID, ctx: Ctx = Depends(require("campaigns.manage"))):
    c = _campaign(ctx, campaign_id)
    return campaigns.preview_audience(ctx.db, ctx.business_id, c.channel, campaigns.audience_rules(ctx.db, c))


class ScheduleIn(BaseModel):
    scheduled_at: datetime | None = None  # None = send now


@router.post("/campaigns/{campaign_id}/send")
def send(campaign_id: uuid.UUID, body: ScheduleIn, ctx: Ctx = Depends(require("campaigns.manage"))):
    from app.worker.tasks import send_campaign_batch

    c = _campaign(ctx, campaign_id)
    if body.scheduled_at and body.scheduled_at > datetime.now(UTC):
        campaigns.check_can_send(ctx.db, ctx.tenant, c.channel)
        c.scheduled_at = body.scheduled_at
        c.status = CampaignStatus.scheduled
        audit(ctx.db, "campaign.scheduled", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="campaign",
              entity_id=c.id, data={"at": body.scheduled_at.isoformat()})
        ctx.db.commit()
        return _campaign_out(c)
    campaigns.launch(ctx.db, ctx.tenant, c)
    audit(ctx.db, "campaign.sent", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="campaign", entity_id=c.id)
    ctx.db.commit()
    send_campaign_batch.delay(str(c.id), str(c.tenant_id))
    ctx.db.refresh(c)
    return _campaign_out(c)


@router.post("/campaigns/{campaign_id}/cancel")
def cancel(campaign_id: uuid.UUID, ctx: Ctx = Depends(require("campaigns.manage"))):
    c = _campaign(ctx, campaign_id)
    campaigns.cancel(ctx.db, c)
    audit(ctx.db, "campaign.cancelled", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="campaign", entity_id=c.id)
    ctx.db.commit()
    return _campaign_out(c)


# ---------------------------------------------------------------- automations
class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    trigger: str
    trigger_config: dict = Field(default_factory=dict)
    actions: list[dict]
    is_active: bool = True
    max_per_customer: int | None = Field(None, ge=1, le=1000)


def _rule_out(db, r: AutomationRule) -> dict:
    stats = dict(db.execute(select(AutomationExecution.status, func.count())
                            .where(AutomationExecution.rule_id == r.id)
                            .group_by(AutomationExecution.status)).all())
    return {"id": r.id, "name": r.name, "trigger": r.trigger, "trigger_config": r.trigger_config,
            "actions": r.actions, "is_active": r.is_active, "max_per_customer": r.max_per_customer,
            "executions": stats, "updated_at": r.updated_at}


@router.get("/automations")
def list_rules(ctx: Ctx = Depends(require("automations.manage"))):
    rules = ctx.db.scalars(select(AutomationRule).where(AutomationRule.business_id == ctx.business_id)
                           .order_by(AutomationRule.created_at)).all()
    return {"items": [_rule_out(ctx.db, r) for r in rules],
            "available": plans.has_feature(ctx.db, ctx.tenant, "automations"),
            "advanced": plans.has_feature(ctx.db, ctx.tenant, "advanced_automations")}


@router.post("/automations", status_code=201)
def create_rule(body: RuleIn, ctx: Ctx = Depends(require("automations.manage"))):
    automation.validate_rule(body.trigger, body.actions, body.trigger_config)
    automation.check_plan(ctx.db, ctx.tenant, body.trigger)
    r = AutomationRule(tenant_id=ctx.tenant_id, business_id=ctx.business_id, **body.model_dump())
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx.db, "automation.created", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="automation", entity_id=r.id)
    ctx.db.commit()
    return _rule_out(ctx.db, r)


@router.put("/automations/{rule_id}")
def update_rule(rule_id: uuid.UUID, body: RuleIn, ctx: Ctx = Depends(require("automations.manage"))):
    r = ctx.db.get(AutomationRule, rule_id)
    if not r or r.business_id != ctx.business_id:
        raise NotFound("Automatización no encontrada")
    automation.validate_rule(body.trigger, body.actions, body.trigger_config)
    if body.is_active:
        automation.check_plan(ctx.db, ctx.tenant, body.trigger)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    audit(ctx.db, "automation.updated", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="automation", entity_id=r.id,
          data={"is_active": r.is_active})
    ctx.db.commit()
    return _rule_out(ctx.db, r)


@router.get("/automations/{rule_id}/executions")
def rule_executions(rule_id: uuid.UUID, ctx: Ctx = Depends(require("automations.manage"))):
    r = ctx.db.get(AutomationRule, rule_id)
    if not r or r.business_id != ctx.business_id:
        raise NotFound("Automatización no encontrada")
    rows = ctx.db.scalars(select(AutomationExecution).where(AutomationExecution.rule_id == r.id)
                          .order_by(AutomationExecution.created_at.desc()).limit(100)).all()
    return [{"id": e.id, "customer_id": e.customer_id, "status": e.status, "result": e.result, "error": e.error,
             "created_at": e.created_at, "finished_at": e.finished_at} for e in rows]
