"""AI program assistant endpoints. Proposals only; applying them goes through the normal validated rules."""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from app.api.deps import Ctx, platform_ctx, require
from app.core.errors import AppError, NotFound
from app.models import AISuggestion, AutomationRule, Campaign, LoyaltyCard, LoyaltyProgram, Reward
from app.schemas.business import AccumulationRules, ProgramIn
from app.services import ai, plans
from app.services.audit import audit

router = APIRouter(tags=["ai"])


class BriefIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    sector: str | None = Field(None, max_length=60)
    city: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=1500)
    average_ticket_eur: float | None = Field(None, ge=0, le=100_000)
    visit_frequency: str | None = Field(None, max_length=120)
    goal: str | None = Field(None, max_length=500)
    locale: str = Field("es", pattern="^(es|en|fr|ar)$")


def _usage_out(r: ai.AIResult, cost: int) -> dict:
    return {"provider": r.provider, "model": r.model, "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens, "cost_micros": cost}


@router.get("/ai/status")
def status(ctx: Ctx = Depends(require("program.manage"))):
    p = ai.get_provider()
    left = plans.remaining_monthly(ctx.db, ctx.tenant, "ai_requests_month", ai.USAGE_METRIC)
    return {"configured": p.is_configured(), "provider": p.name, "remaining_this_month": left}


@router.post("/platform/ai/program-suggestion")
def platform_suggestion(body: BriefIn, ctx: Ctx = Depends(platform_ctx)):
    """Used by the 'Crear nuevo negocio' form: the superadmin reviews and edits the fields before saving."""
    ai.check_budget(ctx.db)
    r = ai.get_provider().propose_program(ai.brief_from(body.model_dump()))
    cost = ai.cost_micros(ctx.db, r.input_tokens, r.output_tokens)
    audit(ctx.db, "ai.program_suggested", ctx.actor(), entity_type="ai", data=_usage_out(r, cost))
    ctx.db.commit()
    return {"proposal": r.proposal.model_dump(), "usage": _usage_out(r, cost)}


@router.post("/business/ai/program-suggestion", status_code=201)
def business_suggestion(body: BriefIn, ctx: Ctx = Depends(require("program.manage"))):
    ai.check_budget(ctx.db, ctx.tenant)
    brief = ai.brief_from(body.model_dump())
    provider = ai.get_provider()
    r = provider.propose_program(brief)
    cost = ai.cost_micros(ctx.db, r.input_tokens, r.output_tokens)
    s = AISuggestion(tenant_id=ctx.tenant_id, business_id=ctx.business_id, requested_by=ctx.user.id,
                     provider=r.provider, model=r.model, input=brief, output=r.proposal.model_dump(),
                     input_tokens=r.input_tokens, output_tokens=r.output_tokens, cost_micros=cost)
    ctx.db.add(s)
    plans.record_usage(ctx.db, ctx.tenant_id, ai.USAGE_METRIC, 1, cost)
    ctx.db.flush()
    audit(ctx.db, "ai.program_suggested", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="ai_suggestion",
          entity_id=s.id, data=_usage_out(r, cost))
    ctx.db.commit()
    return {"id": s.id, "proposal": s.output, "usage": _usage_out(r, cost)}


class ApplyIn(BaseModel):
    proposal: ai.Proposal | None = None  # edited version; None = apply as proposed
    program: bool = True
    colors: bool = True
    rewards: bool = True
    campaigns: bool = False
    automations: bool = False


def _validated_program(**kw) -> ProgramIn:
    try:
        return ProgramIn(**kw)
    except ValidationError as exc:
        msgs = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in exc.errors())
        raise AppError(f"La propuesta no es válida: {msgs}", "invalid_program", 422) from exc


def _suggestion(ctx: Ctx, sid: uuid.UUID) -> AISuggestion:
    s = ctx.db.get(AISuggestion, sid)
    if not s or s.business_id != ctx.business_id:
        raise NotFound("Propuesta no encontrada")
    if s.status not in ("proposed",):
        raise AppError("Esta propuesta ya se aplicó o se descartó", "suggestion_state", 409)
    return s


@router.post("/business/ai/suggestions/{suggestion_id}/apply")
def apply(suggestion_id: uuid.UUID, body: ApplyIn, ctx: Ctx = Depends(require("program.manage"))):
    s = _suggestion(ctx, suggestion_id)
    edited = body.proposal is not None
    p = body.proposal or ai.Proposal.model_validate(s.output)
    applied: list[str] = []

    program = ctx.db.scalar(select(LoyaltyProgram).where(LoyaltyProgram.business_id == ctx.business_id)
                            .order_by(LoyaltyProgram.created_at).limit(1))
    if body.program and program:
        # validate with the same rules as a manual program definition
        spec = _validated_program(
            name=p.program_name, type=p.program_type, stamps_required=p.stamps_required,
            points_per_visit=p.points_per_visit, points_per_currency_unit=p.points_per_euro,
            spend_goal_cents=p.spend_goal_euros * 100 if p.spend_goal_euros else None,
            reward_description=p.reward_description, terms=p.terms or None, welcome_stamps=p.welcome_stamps,
            reward_expiry_days=p.reward_expiry_days,
            accumulation_rules=AccumulationRules(**{**program.accumulation_rules, "cooldown_minutes": p.cooldown_minutes}),
            rewards=[{"name": r.name, "cost": r.cost, "kind": r.kind} for r in p.rewards],
        )
        if spec.type != program.type:
            has_cards = ctx.db.scalar(select(func.count()).select_from(LoyaltyCard)
                                      .where(LoyaltyCard.program_id == program.id))
            if has_cards:
                raise AppError("El programa ya tiene tarjetas emitidas: no se puede cambiar el tipo. "
                               "Elige el mismo tipo en la propuesta.", "program_type_locked", 409)
            if spec.type.value != "stamps":
                plans.require_feature(ctx.db, ctx.tenant, "points", "Los programas de puntos")
            program.type = spec.type
        for field in ("name", "stamps_required", "points_per_visit", "points_per_currency_unit", "spend_goal_cents",
                      "reward_description", "terms", "welcome_stamps", "reward_expiry_days"):
            setattr(program, field, getattr(spec, field))
        program.accumulation_rules = spec.accumulation_rules.model_dump()
        applied.append("program")
        if body.rewards:
            existing = {r.name.lower() for r in program.rewards}
            for r in spec.rewards:
                if r.name.lower() not in existing:
                    ctx.db.add(Reward(tenant_id=ctx.tenant_id, program_id=program.id, **r.model_dump()))
            applied.append("rewards")
        ctx.business.onboarding = {**(ctx.business.onboarding or {}), "program": True, "rewards": True}

    if body.colors:
        ctx.business.primary_color = p.colors.primary.upper()
        ctx.business.secondary_color = p.colors.secondary.upper()
        ctx.business.text_color = p.colors.text.upper()
        applied.append("colors")

    if body.campaigns:
        for c in p.campaigns:  # drafts only: sending still requires consent checks and an explicit send
            ctx.db.add(Campaign(tenant_id=ctx.tenant_id, business_id=ctx.business_id, created_by=ctx.user.id,
                                name=c.name, channel=c.channel, template_key=c.template_key, subject=c.subject,
                                body=c.body, audience={"filter": c.audience}))
        applied.append("campaigns")

    if body.automations:
        for a in p.automations:  # created disabled; the admin activates them
            cfg = {"days": a.days or 30} if a.trigger == "inactive_days" else {}
            ctx.db.add(AutomationRule(tenant_id=ctx.tenant_id, business_id=ctx.business_id, name=a.name,
                                      trigger=a.trigger, trigger_config=cfg, is_active=False,
                                      actions=[{"type": "send_message", "channel": "email", "template_key": a.template_key}]))
        applied.append("automations")

    s.status = "edited" if edited else "accepted"
    if edited:
        s.output = {**s.output, "_applied_version": p.model_dump()}
    audit(ctx.db, "ai.suggestion_applied", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="ai_suggestion",
          entity_id=s.id, data={"applied": applied, "edited": edited})
    ctx.db.commit()
    return {"applied": applied, "status": s.status}


@router.post("/business/ai/suggestions/{suggestion_id}/reject")
def reject(suggestion_id: uuid.UUID, ctx: Ctx = Depends(require("program.manage"))):
    s = _suggestion(ctx, suggestion_id)
    s.status = "rejected"
    audit(ctx.db, "ai.suggestion_rejected", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="ai_suggestion", entity_id=s.id)
    ctx.db.commit()
    return {"status": s.status}
