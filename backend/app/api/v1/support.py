"""Support: tickets between businesses and the platform team, internal notes, knowledge base.

Businesses see only their own tickets (RLS) and never internal notes. The platform team sees everything."""

import re
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import Ctx, platform_ctx, require
from app.core.errors import Conflict, NotFound
from app.models import KBArticle, SupportTicket, Tenant, TicketMessage, User
from app.services.audit import audit

router = APIRouter(tags=["support"])

PRIORITIES = "^(low|normal|high|urgent)$"
STATUSES = "^(open|pending|resolved|closed)$"
CATEGORIES = "^(general|billing|wallet|campaigns|technical|privacy|other)$"


def _ticket_out(t: SupportTicket, tenant_name: str | None = None, messages: int | None = None) -> dict:
    return {"id": t.id, "tenant_id": t.tenant_id, "tenant_name": tenant_name, "subject": t.subject,
            "category": t.category, "priority": t.priority, "status": t.status, "assigned_to": t.assigned_to,
            "created_at": t.created_at, "updated_at": t.updated_at, "messages": messages}


def _messages(ctx: Ctx, ticket_id: uuid.UUID, include_internal: bool) -> list[dict]:
    stmt = (select(TicketMessage, User.full_name, User.is_superadmin)
            .outerjoin(User, User.id == TicketMessage.author_user_id)
            .where(TicketMessage.ticket_id == ticket_id).order_by(TicketMessage.created_at))
    if not include_internal:
        stmt = stmt.where(TicketMessage.is_internal.is_(False))
    return [{"id": m.id, "body": m.body, "is_internal": m.is_internal, "author": name,
             "from_platform": bool(staff), "created_at": m.created_at} for m, name, staff in ctx.db.execute(stmt)]


# ---------------------------------------------------------------- business side
class TicketIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    category: str = Field("general", pattern=CATEGORIES)
    priority: str = Field("normal", pattern="^(low|normal|high)$")  # "urgent" is set by the platform team
    body: str = Field(min_length=3, max_length=10_000)


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)


@router.get("/support/tickets")
def my_tickets(ctx: Ctx = Depends(require("support.use"))):
    counts = (select(TicketMessage.ticket_id, func.count().label("n")).where(TicketMessage.is_internal.is_(False))
              .group_by(TicketMessage.ticket_id).subquery())
    rows = ctx.db.execute(select(SupportTicket, func.coalesce(counts.c.n, 0))
                          .outerjoin(counts, counts.c.ticket_id == SupportTicket.id)
                          .where(SupportTicket.tenant_id == ctx.tenant_id)
                          .order_by(SupportTicket.updated_at.desc()).limit(100)).all()
    return [_ticket_out(t, messages=n) for t, n in rows]


@router.post("/support/tickets", status_code=201)
def open_ticket(body: TicketIn, ctx: Ctx = Depends(require("support.use"))):
    t = SupportTicket(tenant_id=ctx.tenant_id, business_id=ctx.business.id if ctx.business else None,
                      created_by=ctx.user.id, subject=body.subject, category=body.category, priority=body.priority)
    ctx.db.add(t)
    ctx.db.flush()
    ctx.db.add(TicketMessage(tenant_id=ctx.tenant_id, ticket_id=t.id, author_user_id=ctx.user.id, body=body.body))
    audit(ctx.db, "support.ticket_opened", ctx.actor(), tenant_id=ctx.tenant_id, entity_type="ticket", entity_id=t.id)
    ctx.db.commit()
    return _ticket_out(t)


def _own_ticket(ctx: Ctx, ticket_id: uuid.UUID) -> SupportTicket:
    t = ctx.db.get(SupportTicket, ticket_id)  # RLS: other tenants' tickets are invisible
    if not t or t.tenant_id != ctx.tenant_id:
        raise NotFound("Solicitud no encontrada")
    return t


@router.get("/support/tickets/{ticket_id}")
def my_ticket(ticket_id: uuid.UUID, ctx: Ctx = Depends(require("support.use"))):
    t = _own_ticket(ctx, ticket_id)
    # internal notes are shown only to the platform team, even when it is browsing in support mode
    return {**_ticket_out(t), "thread": _messages(ctx, t.id, include_internal=False)}


@router.post("/support/tickets/{ticket_id}/reply", status_code=201)
def reply_my_ticket(ticket_id: uuid.UUID, body: ReplyIn, ctx: Ctx = Depends(require("support.use"))):
    t = _own_ticket(ctx, ticket_id)
    if t.status == "closed":
        raise Conflict("La solicitud está cerrada. Abre una nueva si lo necesitas.")
    ctx.db.add(TicketMessage(tenant_id=t.tenant_id, ticket_id=t.id, author_user_id=ctx.user.id, body=body.body))
    t.status = "open"
    ctx.db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- knowledge base (read)
@router.get("/support/kb")
def kb(ctx: Ctx = Depends(require("support.use")), q: str | None = Query(None, max_length=100)):
    stmt = select(KBArticle).where(KBArticle.is_published.is_(True))
    if q:
        stmt = stmt.where(KBArticle.title.ilike(f"%{q}%") | KBArticle.body_md.ilike(f"%{q}%"))
    return [{"id": a.id, "slug": a.slug, "title": a.title, "category": a.category, "body_md": a.body_md}
            for a in ctx.db.scalars(stmt.order_by(KBArticle.category, KBArticle.title).limit(50))]


# ---------------------------------------------------------------- platform side
@router.get("/platform/support/tickets")
def all_tickets(ctx: Ctx = Depends(platform_ctx), status: str | None = Query(None, pattern=STATUSES),
                priority: str | None = Query(None, pattern=PRIORITIES)):
    stmt = select(SupportTicket, Tenant.name).join(Tenant, Tenant.id == SupportTicket.tenant_id)
    if status:
        stmt = stmt.where(SupportTicket.status == status)
    if priority:
        stmt = stmt.where(SupportTicket.priority == priority)
    order = func.array_position(["urgent", "high", "normal", "low"], SupportTicket.priority)
    rows = ctx.db.execute(stmt.order_by(order, SupportTicket.updated_at.desc()).limit(200)).all()
    return [_ticket_out(t, name) for t, name in rows]


@router.get("/platform/support/tickets/{ticket_id}")
def platform_ticket(ticket_id: uuid.UUID, ctx: Ctx = Depends(platform_ctx)):
    t = ctx.db.get(SupportTicket, ticket_id)
    if not t:
        raise NotFound("Solicitud no encontrada")
    return {**_ticket_out(t, ctx.db.get(Tenant, t.tenant_id).name), "thread": _messages(ctx, t.id, include_internal=True)}


class PlatformReplyIn(ReplyIn):
    internal: bool = False


@router.post("/platform/support/tickets/{ticket_id}/reply", status_code=201)
def platform_reply(ticket_id: uuid.UUID, body: PlatformReplyIn, ctx: Ctx = Depends(platform_ctx)):
    t = ctx.db.get(SupportTicket, ticket_id)
    if not t:
        raise NotFound("Solicitud no encontrada")
    ctx.db.add(TicketMessage(tenant_id=t.tenant_id, ticket_id=t.id, author_user_id=ctx.user.id, body=body.body,
                             is_internal=body.internal))
    if not body.internal and t.status == "open":
        t.status = "pending"  # waiting for the business
    audit(ctx.db, "support.internal_note" if body.internal else "support.replied", ctx.actor(),
          tenant_id=t.tenant_id, entity_type="ticket", entity_id=t.id)
    ctx.db.commit()
    return {"ok": True}


class TicketUpdate(BaseModel):
    status: str | None = Field(None, pattern=STATUSES)
    priority: str | None = Field(None, pattern=PRIORITIES)
    assign_to_me: bool | None = None


@router.patch("/platform/support/tickets/{ticket_id}")
def update_ticket(ticket_id: uuid.UUID, body: TicketUpdate, ctx: Ctx = Depends(platform_ctx)):
    t = ctx.db.get(SupportTicket, ticket_id)
    if not t:
        raise NotFound("Solicitud no encontrada")
    if body.status:
        t.status = body.status
    if body.priority:
        t.priority = body.priority
    if body.assign_to_me is not None:
        t.assigned_to = ctx.user.id if body.assign_to_me else None
    audit(ctx.db, "support.ticket_updated", ctx.actor(), tenant_id=t.tenant_id, entity_type="ticket", entity_id=t.id,
          data=body.model_dump(exclude_none=True))
    ctx.db.commit()
    return _ticket_out(t)


class ArticleIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    body_md: str = Field(min_length=1, max_length=50_000)
    category: str = Field("general", max_length=60)
    is_published: bool = True


def _slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:100] or "articulo"
    return f"{s}-{uuid.uuid4().hex[:6]}"


@router.get("/platform/support/kb")
def platform_kb(ctx: Ctx = Depends(platform_ctx)):
    return [{"id": a.id, "slug": a.slug, "title": a.title, "category": a.category, "body_md": a.body_md,
             "is_published": a.is_published, "updated_at": a.updated_at}
            for a in ctx.db.scalars(select(KBArticle).order_by(KBArticle.category, KBArticle.title))]


@router.post("/platform/support/kb", status_code=201)
def create_article(body: ArticleIn, ctx: Ctx = Depends(platform_ctx)):
    a = KBArticle(slug=_slug(body.title), **body.model_dump())
    ctx.db.add(a)
    audit(ctx.db, "kb.created", ctx.actor(), entity_type="kb_article", entity_id=a.slug)
    ctx.db.commit()
    return {"id": a.id}


@router.put("/platform/support/kb/{article_id}")
def update_article(article_id: uuid.UUID, body: ArticleIn, ctx: Ctx = Depends(platform_ctx)):
    a = ctx.db.get(KBArticle, article_id)
    if not a:
        raise NotFound("Artículo no encontrado")
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    audit(ctx.db, "kb.updated", ctx.actor(), entity_type="kb_article", entity_id=a.slug)
    ctx.db.commit()
    return {"ok": True}
