"""Wallet passes, consents, marketing campaigns, communications and automations."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TenantMixin, TimestampMixin, str_enum, uuid_pk


# ---------------------------------------------------------------- wallet
class WalletPass(Base, TenantMixin, TimestampMixin):
    __tablename__ = "wallet_passes"
    __table_args__ = (UniqueConstraint("card_id", "platform", name="uq_wallet_card_platform"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_cards.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(10))  # apple | google
    serial_number: Mapped[str] = mapped_column(String(64))
    # Apple: hash of the authenticationToken embedded in pass.json
    auth_token_hash: Mapped[str | None] = mapped_column(String(64))
    google_object_id: Mapped[str | None] = mapped_column(String(200))
    pass_version: Mapped[int] = mapped_column(Integer, default=0)  # card.version last delivered
    last_pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    installed: Mapped[bool] = mapped_column(Boolean, default=False)


class WalletDeviceRegistration(Base, TenantMixin):
    """Apple Wallet web-service registrations (device ↔ pass)."""

    __tablename__ = "wallet_device_registrations"
    __table_args__ = (UniqueConstraint("device_library_id", "pass_id", name="uq_wallet_device_pass"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    pass_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wallet_passes.id", ondelete="CASCADE"), index=True)
    device_library_id: Mapped[str] = mapped_column(String(128), index=True)
    push_token: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- consents
class Channel(enum.StrEnum):
    email = "email"
    sms = "sms"
    whatsapp = "whatsapp"
    wallet = "wallet"


class CommunicationConsent(Base, TenantMixin):
    """Append-only consent history: every grant / withdrawal is a new row."""

    __tablename__ = "communication_consents"
    __table_args__ = (Index("ix_consent_customer_channel", "customer_id", "channel", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(20))  # email | sms | whatsapp | terms
    purpose: Mapped[str] = mapped_column(String(30), default="marketing")  # marketing | terms | privacy
    granted: Mapped[bool] = mapped_column(Boolean)
    text_version: Mapped[str] = mapped_column(String(40))
    text_snapshot: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30))  # registration_form | unsubscribe_link | admin | customer_portal
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(400))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SuppressionEntry(Base, TenantMixin):
    """Exclusion list: addresses that must never receive marketing on a channel."""

    __tablename__ = "suppression_list"
    __table_args__ = (UniqueConstraint("tenant_id", "channel", "address_hash", name="uq_suppression"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    channel: Mapped[str] = mapped_column(String(20))
    address_hash: Mapped[str] = mapped_column(String(64))  # sha256(normalised address)
    reason: Mapped[str] = mapped_column(String(40))  # unsubscribe | bounce | complaint | manual
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- marketing
class Segment(Base, TenantMixin, TimestampMixin):
    __tablename__ = "segments"

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    # {"filter": "inactive_30"} or {"all": [{"field": "visits_count", "op": "gte", "value": 5}]}
    rules: Mapped[dict] = mapped_column(JSONB, default=dict)


class CampaignStatus(enum.StrEnum):
    draft = "draft"
    scheduled = "scheduled"
    sending = "sending"
    sent = "sent"
    cancelled = "cancelled"
    failed = "failed"


class Campaign(Base, TenantMixin, TimestampMixin):
    __tablename__ = "campaigns"
    __table_args__ = (Index("ix_campaigns_status_scheduled", "status", "scheduled_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    channel: Mapped[str] = mapped_column(String(20))
    template_key: Mapped[str | None] = mapped_column(String(40))
    subject: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    # WhatsApp needs a Meta-approved template name + language
    whatsapp_template: Mapped[dict | None] = mapped_column(JSONB)
    variables: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"descuento": "15%"}
    segment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("segments.id", ondelete="SET NULL"))
    audience: Mapped[dict] = mapped_column(JSONB, default=dict)  # inline rules if no segment
    status: Mapped[CampaignStatus] = mapped_column(str_enum(CampaignStatus, "campaign_status"), default=CampaignStatus.draft)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)


class CampaignRecipient(Base, TenantMixin):
    __tablename__ = "campaign_recipients"
    __table_args__ = (
        UniqueConstraint("campaign_id", "customer_id", name="uq_campaign_recipient"),
        Index("ix_recipients_campaign_status", "campaign_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    address: Mapped[str | None] = mapped_column(String(200))
    # pending | sent | delivered | failed | skipped_no_consent | skipped_suppressed | skipped_no_address | skipped_limit
    status: Mapped[str] = mapped_column(String(30), default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(200))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CommunicationLog(Base, TenantMixin):
    __tablename__ = "communication_logs"
    __table_args__ = (Index("ix_commlog_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))  # campaign | automation | transactional
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    automation_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("automation_executions.id", ondelete="SET NULL")
    )
    provider: Mapped[str | None] = mapped_column(String(40))
    provider_message_id: Mapped[str | None] = mapped_column(String(200), index=True)
    status: Mapped[str] = mapped_column(String(20))  # sent | failed | delivered | bounced
    error: Mapped[str | None] = mapped_column(Text)
    cost_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- automations
class AutomationRule(Base, TenantMixin, TimestampMixin):
    __tablename__ = "automation_rules"

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    # customer_registered | stamp_added | reward_unlocked | reward_redeemed | inactive_days | birthday
    trigger: Mapped[str] = mapped_column(String(40), index=True)
    trigger_config: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"days": 30}
    conditions: Mapped[dict] = mapped_column(JSONB, default=dict)
    # [{"type": "send_message", "channel": "email", "template_key": "welcome", "body": "...", "subject": "..."},
    #  {"type": "add_stamps", "amount": 1}, {"type": "grant_reward", "reward_id": "..."}, {"type": "tag", "tag": "inactive"}]
    actions: Mapped[list] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    max_per_customer: Mapped[int | None] = mapped_column(Integer)  # null = unlimited (dedupe still applies)


class AutomationExecution(Base, TenantMixin):
    __tablename__ = "automation_executions"
    __table_args__ = (UniqueConstraint("rule_id", "dedupe_key", name="uq_automation_dedupe"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    rule_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("automation_rules.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    dedupe_key: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | running | done | failed | skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- support
class SupportTicket(Base, TenantMixin, TimestampMixin):
    __tablename__ = "support_tickets"

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("businesses.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    subject: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40), default="general")
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # low | normal | high | urgent
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | pending | resolved | closed


class TicketMessage(Base, TenantMixin):
    __tablename__ = "ticket_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"), index=True)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=False)  # internal note (superadmin only)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KBArticle(Base, TimestampMixin):
    __tablename__ = "kb_articles"

    id: Mapped[uuid.UUID] = uuid_pk()
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    body_md: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(60), default="general")
    locale: Mapped[str] = mapped_column(String(10), default="es")
    is_published: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------- AI
class AISuggestion(Base, TenantMixin):
    __tablename__ = "ai_suggestions"

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    input: Mapped[dict] = mapped_column(JSONB)
    output: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="proposed")  # proposed | accepted | edited | rejected | failed
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- transactional outbox
class OutboxEvent(Base):
    """Domain events written in the same transaction as the change that caused them.
    A worker drains this table, so events are never lost if Redis/Celery is down."""

    __tablename__ = "outbox_events"
    __table_args__ = (Index("ix_outbox_pending", "processed_at", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
