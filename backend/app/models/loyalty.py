"""Businesses, loyalty programs, customers, cards, the immutable ledger and rewards."""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.base import TenantMixin, TimestampMixin, str_enum, uuid_pk


class BusinessStatus(enum.StrEnum):
    active = "active"
    paused = "paused"
    archived = "archived"


class Business(Base, TenantMixin, TimestampMixin):
    __tablename__ = "businesses"

    id: Mapped[uuid.UUID] = uuid_pk()
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    tax_id: Mapped[str | None] = mapped_column(String(40))
    sector: Mapped[str | None] = mapped_column(String(60))
    description: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(String(250))
    city: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(2), default="ES")
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(CITEXT)
    website: Mapped[str | None] = mapped_column(String(250))
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Madrid")
    locale: Mapped[str] = mapped_column(String(10), default="es")
    logo_path: Mapped[str | None] = mapped_column(String(300))
    card_image_path: Mapped[str | None] = mapped_column(String(300))
    primary_color: Mapped[str] = mapped_column(String(7), default="#111827")
    secondary_color: Mapped[str] = mapped_column(String(7), default="#F59E0B")
    text_color: Mapped[str] = mapped_column(String(7), default="#FFFFFF")
    # {"name": "required", "email": "required", "phone": "optional", "birthdate": "hidden"}
    registration_fields: Mapped[dict] = mapped_column(JSONB, default=dict)
    privacy_policy_url: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[BusinessStatus] = mapped_column(
        str_enum(BusinessStatus, "business_status"), default=BusinessStatus.active
    )
    onboarding: Mapped[dict] = mapped_column(JSONB, default=dict)  # wizard progress flags


class ProgramType(enum.StrEnum):
    stamps = "stamps"  # N stamps = reward
    points = "points"  # points per visit, rewards cost points
    visits = "visits"  # reward every N visits (stamp-like, visit is the unit)
    spend = "spend"  # points per currency unit spent
    goal = "goal"  # discount when cumulative spend reaches a goal
    custom = "custom"


class LoyaltyProgram(Base, TenantMixin, TimestampMixin):
    __tablename__ = "loyalty_programs"
    __table_args__ = (
        CheckConstraint("stamps_required IS NULL OR stamps_required BETWEEN 1 AND 100", name="ck_stamps_required"),
        CheckConstraint("welcome_stamps >= 0", name="ck_welcome_stamps"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    type: Mapped[ProgramType] = mapped_column(str_enum(ProgramType, "program_type"))
    stamps_required: Mapped[int | None] = mapped_column(Integer)
    points_per_visit: Mapped[int | None] = mapped_column(Integer)
    points_per_currency_unit: Mapped[int | None] = mapped_column(Integer)  # spend programs
    spend_goal_cents: Mapped[int | None] = mapped_column(Integer)  # goal programs
    reward_description: Mapped[str | None] = mapped_column(String(250))
    terms: Mapped[str | None] = mapped_column(Text)
    welcome_stamps: Mapped[int] = mapped_column(Integer, default=0)
    welcome_points: Mapped[int] = mapped_column(Integer, default=0)
    card_expiry_days: Mapped[int | None] = mapped_column(Integer)  # inactivity expiry
    reward_expiry_days: Mapped[int | None] = mapped_column(Integer)
    # {"cooldown_minutes": 5, "max_per_day": 3, "max_per_operation": 5}
    accumulation_rules: Mapped[dict] = mapped_column(JSONB, default=dict)
    # {"carry_over_extra_stamps": true, "require_confirmation": true}
    redemption_rules: Mapped[dict] = mapped_column(JSONB, default=dict)
    allow_multiple_cards: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # card design overrides: {"label_stamps": "Cafés", "stamp_icon": "coffee", "background": "#..."}
    design: Mapped[dict] = mapped_column(JSONB, default=dict)

    business: Mapped[Business] = relationship(lazy="joined")
    rewards: Mapped[list["Reward"]] = relationship(back_populates="program", lazy="selectin", order_by="Reward.cost")


class Reward(Base, TenantMixin, TimestampMixin):
    __tablename__ = "rewards"
    __table_args__ = (CheckConstraint("cost > 0", name="ck_reward_cost"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    program_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_programs.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    cost: Mapped[int] = mapped_column(Integer)  # stamps or points depending on program type
    kind: Mapped[str] = mapped_column(String(20), default="standard")  # standard | birthday | welcome
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    program: Mapped[LoyaltyProgram] = relationship(back_populates="rewards")


class CustomerStatus(enum.StrEnum):
    active = "active"
    blocked = "blocked"
    erased = "erased"  # GDPR erasure: personal data anonymised, ledger kept


class Customer(Base, TenantMixin, TimestampMixin):
    __tablename__ = "customers"
    __table_args__ = (
        Index("uq_customers_business_email", "business_id", "email", unique=True, postgresql_where=text("email IS NOT NULL")),
        Index("uq_customers_business_phone", "business_id", "phone_e164", unique=True, postgresql_where=text("phone_e164 IS NOT NULL")),
        Index("ix_customers_business_last_visit", "business_id", "last_visit_at"),
        Index("ix_customers_business_created", "business_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str | None] = mapped_column(String(160))
    email: Mapped[str | None] = mapped_column(CITEXT)
    phone_e164: Mapped[str | None] = mapped_column(String(20))
    birthdate: Mapped[date | None] = mapped_column(Date)
    locale: Mapped[str] = mapped_column(String(10), default="es")
    status: Mapped[CustomerStatus] = mapped_column(str_enum(CustomerStatus, "customer_status"), default=CustomerStatus.active)
    source: Mapped[str] = mapped_column(String(30), default="qr")  # qr | staff | import | api
    last_visit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    visits_count: Mapped[int] = mapped_column(Integer, default=0)
    # current marketing consent per channel (history lives in communication_consents)
    consent_email: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_sms: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_whatsapp: Mapped[bool] = mapped_column(Boolean, default=False)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terms_version: Mapped[str | None] = mapped_column(String(40))
    notes: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(JSONB, default=list)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CardStatus(enum.StrEnum):
    active = "active"
    suspended = "suspended"
    expired = "expired"
    closed = "closed"


class LoyaltyCard(Base, TenantMixin, TimestampMixin):
    __tablename__ = "loyalty_cards"
    __table_args__ = (
        CheckConstraint("stamps_balance >= 0", name="ck_card_stamps_nonneg"),
        CheckConstraint("points_balance >= 0", name="ck_card_points_nonneg"),
        Index("ix_cards_program_customer", "program_id", "customer_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    program_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_programs.id", ondelete="RESTRICT"))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    serial: Mapped[str] = mapped_column(String(40), unique=True)  # public, random, used by wallets
    status: Mapped[CardStatus] = mapped_column(str_enum(CardStatus, "card_status"), default=CardStatus.active)
    stamps_balance: Mapped[int] = mapped_column(Integer, default=0)
    points_balance: Mapped[int] = mapped_column(Integer, default=0)
    spend_total_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    lifetime_stamps: Mapped[int] = mapped_column(Integer, default=0)
    lifetime_points: Mapped[int] = mapped_column(Integer, default=0)
    rewards_redeemed: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)  # bumped on every change (wallet sync)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_stamp_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    program: Mapped[LoyaltyProgram] = relationship(lazy="joined")
    customer: Mapped[Customer] = relationship(lazy="joined")


class QRToken(Base, TenantMixin):
    """Personal QR identifier. The QR payload is F1.<public_id>.<hmac>; no personal data."""

    __tablename__ = "qr_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_cards.id", ondelete="CASCADE"), index=True)
    public_id: Mapped[str] = mapped_column(String(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TxType(enum.StrEnum):
    stamp_added = "stamp_added"
    stamp_removed = "stamp_removed"  # authorised correction
    points_added = "points_added"
    points_deducted = "points_deducted"
    reward_unlocked = "reward_unlocked"
    reward_redeemed = "reward_redeemed"
    reward_expired = "reward_expired"
    visit_registered = "visit_registered"
    welcome_bonus = "welcome_bonus"
    correction = "correction"


class LoyaltyTransaction(Base, TenantMixin):
    """Immutable ledger. A DB trigger rejects UPDATE and DELETE."""

    __tablename__ = "loyalty_transactions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_tx_idempotency"),
        Index("ix_tx_card_created", "card_id", "created_at"),
        Index("ix_tx_business_created", "business_id", "created_at"),
        Index("ix_tx_business_type_created", "business_id", "type", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_cards.id", ondelete="CASCADE"))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    type: Mapped[TxType] = mapped_column(str_enum(TxType, "tx_type"))
    stamps_delta: Mapped[int] = mapped_column(Integer, default=0)
    points_delta: Mapped[int] = mapped_column(Integer, default=0)
    stamps_before: Mapped[int] = mapped_column(Integer)
    stamps_after: Mapped[int] = mapped_column(Integer)
    points_before: Mapped[int] = mapped_column(Integer)
    points_after: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)  # spend programs
    reward_redemption_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reward_redemptions.id", ondelete="SET NULL", use_alter=True)
    )
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("loyalty_transactions.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(20), default="scan")  # scan | manual | automation | system | public
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Visit(Base, TenantMixin):
    __tablename__ = "visits"
    __table_args__ = (Index("ix_visits_business_created", "business_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_cards.id", ondelete="CASCADE"))
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("loyalty_transactions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RedemptionStatus(enum.StrEnum):
    available = "available"
    redeemed = "redeemed"
    expired = "expired"
    cancelled = "cancelled"


class RewardRedemption(Base, TenantMixin, TimestampMixin):
    """A reward instance: unlocked (available) → redeemed | expired | cancelled."""

    __tablename__ = "reward_redemptions"
    __table_args__ = (Index("ix_redemptions_card_status", "card_id", "status"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loyalty_cards.id", ondelete="CASCADE"))
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    reward_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("rewards.id", ondelete="SET NULL"))
    reward_name: Mapped[str] = mapped_column(String(120))  # snapshot
    status: Mapped[RedemptionStatus] = mapped_column(
        str_enum(RedemptionStatus, "redemption_status"), default=RedemptionStatus.available
    )
    unlocked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    redeemed_by_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(20), default="threshold")  # threshold | automation | manual
