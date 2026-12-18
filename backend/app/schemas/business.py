import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, HttpUrl, model_validator

from app.models import BusinessStatus, ProgramType, TenantStatus
from app.schemas.common import ORM, HexColor

FieldMode = Literal["required", "optional", "hidden"]


class RegistrationFields(BaseModel):
    name: FieldMode = "required"
    email: FieldMode = "optional"
    phone: FieldMode = "optional"
    birthdate: FieldMode = "hidden"

    @model_validator(mode="after")
    def _contact(self):
        if self.email == "hidden" and self.phone == "hidden":
            raise ValueError("Debe pedirse al menos email o teléfono para identificar al cliente")
        return self


class AccumulationRules(BaseModel):
    cooldown_minutes: int = Field(5, ge=0, le=1440)  # min time between stamps on the same card
    max_per_day: int | None = Field(None, ge=1, le=100)
    max_per_operation: int = Field(5, ge=1, le=100)


class RedemptionRules(BaseModel):
    carry_over_extra_stamps: bool = True


class RewardIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=1000)
    cost: int = Field(ge=1, le=1_000_000)
    kind: Literal["standard", "birthday", "welcome"] = "standard"
    is_active: bool = True


class ProgramIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: ProgramType = ProgramType.stamps
    stamps_required: int | None = Field(None, ge=1, le=100)
    points_per_visit: int | None = Field(None, ge=0, le=100_000)
    points_per_currency_unit: int | None = Field(None, ge=0, le=10_000)
    spend_goal_cents: int | None = Field(None, ge=100)
    reward_description: str | None = Field(None, max_length=250)
    terms: str | None = Field(None, max_length=5000)
    welcome_stamps: int = Field(0, ge=0, le=50)
    welcome_points: int = Field(0, ge=0, le=100_000)
    card_expiry_days: int | None = Field(None, ge=1, le=3650)
    reward_expiry_days: int | None = Field(None, ge=1, le=3650)
    accumulation_rules: AccumulationRules = AccumulationRules()
    redemption_rules: RedemptionRules = RedemptionRules()
    allow_multiple_cards: bool = False
    is_active: bool = True
    design: dict = Field(default_factory=dict)
    rewards: list[RewardIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _by_type(self):
        t = self.type
        if t in (ProgramType.stamps, ProgramType.visits):
            if not self.stamps_required:
                raise ValueError("Indica cuántos sellos/visitas hacen falta para la recompensa")
            if self.welcome_stamps >= self.stamps_required:
                raise ValueError("Los sellos de bienvenida deben ser menos que los necesarios")
        if t == ProgramType.points and not self.points_per_visit and not self.rewards:
            raise ValueError("Indica los puntos por visita y al menos una recompensa")
        if t == ProgramType.spend and not self.points_per_currency_unit:
            raise ValueError("Indica cuántos puntos se dan por cada euro gastado")
        if t == ProgramType.goal and not self.spend_goal_cents:
            raise ValueError("Indica el objetivo de gasto")
        return self


class BusinessData(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    legal_name: str | None = Field(None, max_length=200)
    tax_id: str | None = Field(None, max_length=40)
    sector: str | None = Field(None, max_length=60)
    description: str | None = Field(None, max_length=2000)
    address: str | None = Field(None, max_length=250)
    city: str | None = Field(None, max_length=120)
    country: str = Field("ES", min_length=2, max_length=2)
    phone: str | None = Field(None, max_length=40)
    email: EmailStr | None = None
    website: HttpUrl | None = None
    timezone: str = "Europe/Madrid"
    locale: Literal["es", "en", "fr", "ar"] = "es"
    primary_color: HexColor = "#111827"
    secondary_color: HexColor = "#F59E0B"
    text_color: HexColor = "#FFFFFF"
    registration_fields: RegistrationFields = RegistrationFields()
    privacy_policy_url: HttpUrl | None = None


class BusinessCreate(BusinessData):
    """Superadmin one-step creation."""

    admin_name: str = Field(min_length=2, max_length=160)
    admin_email: EmailStr
    plan_code: str = "starter"
    start_date: date | None = None
    status: Literal[TenantStatus.active, TenantStatus.pending] = TenantStatus.active
    trial: bool = True
    program: ProgramIn


class BusinessUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=160)
    legal_name: str | None = None
    tax_id: str | None = None
    sector: str | None = None
    description: str | None = None
    address: str | None = None
    city: str | None = None
    country: str | None = Field(None, min_length=2, max_length=2)
    phone: str | None = None
    email: EmailStr | None = None
    website: HttpUrl | None = None
    timezone: str | None = None
    locale: Literal["es", "en", "fr", "ar"] | None = None
    primary_color: HexColor | None = None
    secondary_color: HexColor | None = None
    text_color: HexColor | None = None
    registration_fields: RegistrationFields | None = None
    privacy_policy_url: HttpUrl | None = None


class RewardOut(ORM):
    id: uuid.UUID
    name: str
    description: str | None
    cost: int
    kind: str
    is_active: bool


class ProgramOut(ORM):
    id: uuid.UUID
    business_id: uuid.UUID
    name: str
    type: ProgramType
    stamps_required: int | None
    points_per_visit: int | None
    points_per_currency_unit: int | None
    spend_goal_cents: int | None
    reward_description: str | None
    terms: str | None
    welcome_stamps: int
    welcome_points: int
    card_expiry_days: int | None
    reward_expiry_days: int | None
    accumulation_rules: dict
    redemption_rules: dict
    allow_multiple_cards: bool
    is_active: bool
    design: dict
    rewards: list[RewardOut]


class BusinessOut(ORM):
    id: uuid.UUID
    tenant_id: uuid.UUID
    slug: str
    name: str
    legal_name: str | None
    tax_id: str | None
    sector: str | None
    description: str | None
    address: str | None
    city: str | None
    country: str
    phone: str | None
    email: str | None
    website: str | None
    timezone: str
    locale: str
    logo_url: str | None = None
    card_image_url: str | None = None
    primary_color: str
    secondary_color: str
    text_color: str
    registration_fields: dict
    privacy_policy_url: str | None
    status: BusinessStatus
    onboarding: dict
    created_at: datetime
    registration_url: str | None = None


class BusinessCreatedOut(BaseModel):
    tenant_id: uuid.UUID
    business: BusinessOut
    program: ProgramOut
    admin_user_id: uuid.UUID
    admin_invite_url: str | None
    invite_email_sent: bool
    invite_email_error: str | None = None
    registration_url: str
    qr_png_url: str
