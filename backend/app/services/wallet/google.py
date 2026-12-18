"""Google Wallet API (loyalty): classes, objects, save links and updates.

Required credentials (see docs/CREDENTIALS.md):
  GOOGLE_WALLET_ISSUER_ID, GOOGLE_WALLET_SERVICE_ACCOUNT_FILE (service account JSON key)
"""

import json
import logging
import time
from functools import lru_cache
from urllib.parse import urlparse

import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Business, LoyaltyCard, LoyaltyProgram, ProgramType, WalletPass
from app.services import loyalty_engine as engine
from app.services import storage

log = logging.getLogger("app.wallet.google")
API = "https://walletobjects.googleapis.com/walletobjects/v1"
SCOPE = "https://www.googleapis.com/auth/wallet_object.issuer"
REQUIRED = ["GOOGLE_WALLET_ISSUER_ID", "GOOGLE_WALLET_SERVICE_ACCOUNT_FILE"]


class GoogleNotConfigured(Exception):
    pass


def missing() -> list[str]:
    return [k for k in REQUIRED if not getattr(settings, k)]


def is_configured() -> bool:
    return not missing()


@lru_cache(maxsize=1)
def _service_account(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def service_account() -> dict:
    if not is_configured():
        raise GoogleNotConfigured(f"Google Wallet no configurado: faltan {', '.join(missing())}")
    return _service_account(settings.GOOGLE_WALLET_SERVICE_ACCOUNT_FILE)


def class_id(program: LoyaltyProgram) -> str:
    return f"{settings.GOOGLE_WALLET_ISSUER_ID}.prog_{program.id.hex}"


def object_id(card: LoyaltyCard) -> str:
    return f"{settings.GOOGLE_WALLET_ISSUER_ID}.card_{card.serial}"


def loyalty_class(program: LoyaltyProgram, business: Business) -> dict:
    cls = {
        "id": class_id(program),
        "issuerName": business.name[:20],
        "programName": program.name,
        "hexBackgroundColor": business.primary_color,
        "reviewStatus": "UNDER_REVIEW",
        "countryCode": business.country,
    }
    logo = storage.public_url(business.logo_path)
    if logo and logo.startswith("https://"):  # Google fetches images; it requires public HTTPS URLs
        cls["programLogo"] = {"sourceUri": {"uri": logo}, "contentDescription": {
            "defaultValue": {"language": "es", "value": business.name}}}
    return cls


def loyalty_object(db: Session, card: LoyaltyCard) -> dict:
    program = card.program
    payload = engine.card_qr_payload(db, card)
    if program.type in (ProgramType.stamps, ProgramType.visits):
        points = {"label": "Sellos", "balance": {"string": f"{card.stamps_balance}/{program.stamps_required}"}}
    elif program.type == ProgramType.goal:
        points = {"label": "Acumulado", "balance": {"money": {"micros": card.spend_total_cents * 10_000,
                                                              "currencyCode": "EUR"}}}
    else:
        points = {"label": "Puntos", "balance": {"int": card.points_balance}}
    available = engine.available_rewards(db, card)
    modules = [{"id": "reward", "header": "Recompensa disponible" if available else "Recompensa",
                "body": ", ".join(r.reward_name for r in available) if available
                else (program.reward_description or "—")}]
    if program.terms:
        modules.append({"id": "terms", "header": "Condiciones", "body": program.terms[:1000]})
    obj = {
        "id": object_id(card),
        "classId": class_id(program),
        "state": "ACTIVE" if card.status.value == "active" else "INACTIVE",
        "accountId": card.serial,
        "accountName": card.customer.name or "Cliente",
        "loyaltyPoints": points,
        "barcode": {"type": "QR_CODE", "value": payload, "alternateText": card.serial[-6:]},
        "textModulesData": modules,
    }
    hero = f"{settings.API_BASE_URL}/api/wallet/google/hero/{card.serial}.png?v={card.version}"
    if hero.startswith("https://"):
        obj["heroImage"] = {"sourceUri": {"uri": hero}}
    return obj


def save_link(db: Session, card: LoyaltyCard) -> str:
    sa = service_account()
    business = db.get(Business, card.business_id)
    origin = urlparse(settings.PUBLIC_BASE_URL)
    claims = {
        "iss": sa["client_email"],
        "aud": "google",
        "typ": "savetowallet",
        "iat": int(time.time()),
        "origins": [f"{origin.scheme}://{origin.netloc}"],
        "payload": {"loyaltyClasses": [loyalty_class(card.program, business)],
                    "loyaltyObjects": [loyalty_object(db, card)]},
    }
    token = jwt.encode(claims, sa["private_key"], algorithm="RS256")
    return f"https://pay.google.com/gp/v/save/{token}"


def ensure_pass(db: Session, card: LoyaltyCard) -> WalletPass:
    wp = db.scalar(select(WalletPass).where(WalletPass.card_id == card.id, WalletPass.platform == "google"))
    if not wp:
        wp = WalletPass(tenant_id=card.tenant_id, card_id=card.id, platform="google", serial_number=card.serial,
                        google_object_id=object_id(card))
        db.add(wp)
        db.flush()
    return wp


# ---------------------------------------------------------------- REST updates
_token_cache: dict[str, tuple[str, float]] = {}


def access_token(transport: httpx.BaseTransport | None = None) -> str:
    sa = service_account()
    cached = _token_cache.get(sa["client_email"])
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    now = int(time.time())
    assertion = jwt.encode({"iss": sa["client_email"], "scope": SCOPE, "aud": sa.get("token_uri",
                            "https://oauth2.googleapis.com/token"), "iat": now, "exp": now + 3600},
                           sa["private_key"], algorithm="RS256")
    with httpx.Client(timeout=10, transport=transport) as c:
        r = c.post(sa.get("token_uri", "https://oauth2.googleapis.com/token"),
                   data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    r.raise_for_status()
    data = r.json()
    _token_cache[sa["client_email"]] = (data["access_token"], time.time() + data.get("expires_in", 3600))
    return data["access_token"]


def push_update(db: Session, wp: WalletPass, card: LoyaltyCard, transport: httpx.BaseTransport | None = None) -> dict:
    """PATCH the loyalty object. 404 = the customer never saved the pass (nothing to update)."""
    if not is_configured():
        return {"updated": False, "error": "not_configured"}
    token = access_token(transport)
    body = loyalty_object(db, card)
    with httpx.Client(timeout=10, transport=transport) as c:
        r = c.patch(f"{API}/loyaltyObject/{body['id']}", json=body, headers={"Authorization": f"Bearer {token}"})
    if r.status_code == 404:
        return {"updated": False, "reason": "not_saved"}
    if r.status_code >= 400:
        wp.last_error = f"{r.status_code}: {r.text[:200]}"
        return {"updated": False, "error": wp.last_error}
    wp.installed = True
    wp.last_error = None
    wp.pass_version = card.version
    return {"updated": True}
