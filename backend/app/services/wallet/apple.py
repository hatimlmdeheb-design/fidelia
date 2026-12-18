"""Apple Wallet (PassKit): .pkpass generation, signing, web service and APNs updates.

Required credentials (see docs/CREDENTIALS.md):
  APPLE_PASS_TYPE_ID, APPLE_TEAM_ID, APPLE_PASS_CERT_PATH, APPLE_PASS_KEY_PATH,
  APPLE_PASS_KEY_PASSWORD (optional), APPLE_WWDR_CERT_PATH
"""

import hashlib
import io
import json
import logging
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs7
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import sha256_hex, sign
from app.models import Business, LoyaltyCard, ProgramType, WalletDeviceRegistration, WalletPass
from app.services import loyalty_engine as engine
from app.services.wallet import design

log = logging.getLogger("app.wallet.apple")
REQUIRED = ["APPLE_PASS_TYPE_ID", "APPLE_TEAM_ID", "APPLE_PASS_CERT_PATH", "APPLE_PASS_KEY_PATH", "APPLE_WWDR_CERT_PATH"]


class AppleNotConfigured(Exception):
    pass


def missing() -> list[str]:
    return [k for k in REQUIRED if not getattr(settings, k)]


def is_configured() -> bool:
    return not missing()


@dataclass
class Signer:
    cert: x509.Certificate
    key: object
    wwdr: x509.Certificate


@lru_cache(maxsize=1)
def _signer_cached(cert_path: str, key_path: str, wwdr_path: str, password: str | None) -> Signer:
    with open(cert_path, "rb") as f:
        cert = x509.load_pem_x509_certificate(f.read())
    with open(key_path, "rb") as f:
        key = serialization.load_pem_private_key(f.read(), password.encode() if password else None)
    with open(wwdr_path, "rb") as f:
        data = f.read()
    wwdr = x509.load_pem_x509_certificate(data) if b"BEGIN" in data else x509.load_der_x509_certificate(data)
    return Signer(cert, key, wwdr)


def signer() -> Signer:
    if not is_configured():
        raise AppleNotConfigured(f"Apple Wallet no configurado: faltan {', '.join(missing())}")
    return _signer_cached(settings.APPLE_PASS_CERT_PATH, settings.APPLE_PASS_KEY_PATH,
                          settings.APPLE_WWDR_CERT_PATH, settings.APPLE_PASS_KEY_PASSWORD)


def auth_token(serial: str) -> str:
    """Deterministic per-pass token (Apple requires ≥16 chars). Stored hashed for verification."""
    return sign("apple-pass-auth", serial, 24)


def web_service_url() -> str:
    return f"{settings.API_BASE_URL}/api/wallet/apple"


def pass_json(db: Session, card: LoyaltyCard, business: Business) -> dict:
    program = card.program
    payload = engine.card_qr_payload(db, card)
    available = engine.available_rewards(db, card)
    stamps_prog = program.type in (ProgramType.stamps, ProgramType.visits)
    if stamps_prog:
        header = {"key": "balance", "label": "SELLOS", "value": f"{card.stamps_balance}/{program.stamps_required}",
                  "changeMessage": "Ahora tienes %@ sellos"}
    elif program.type == ProgramType.goal:
        header = {"key": "balance", "label": "ACUMULADO", "value": round(card.spend_total_cents / 100, 2),
                  "currencyCode": "EUR"}
    else:
        header = {"key": "balance", "label": "PUNTOS", "value": card.points_balance,
                  "changeMessage": "Ahora tienes %@ puntos"}
    reward_value = (", ".join(r.reward_name for r in available) if available
                    else (program.reward_description or "—"))
    secondary = [{"key": "reward", "label": "RECOMPENSA DISPONIBLE" if available else "RECOMPENSA",
                  "value": reward_value, "changeMessage": "🎁 %@" if available else None}]
    secondary[0] = {k: v for k, v in secondary[0].items() if v is not None}
    aux = []
    if card.customer.name:
        aux.append({"key": "name", "label": "CLIENTE", "value": card.customer.name})
    if stamps_prog:
        aux.append({"key": "remaining", "label": "TE FALTAN",
                    "value": str(max((program.stamps_required or 0) - card.stamps_balance, 0))})
    from app.services.links import card_url

    back = [
        {"key": "program", "label": "Programa", "value": program.name},
        {"key": "terms", "label": "Condiciones", "value": program.terms or "Consulta en el establecimiento."},
        {"key": "card", "label": "Tu tarjeta online", "value": card_url(card.serial)},
    ]
    if business.address or business.phone:
        back.append({"key": "contact", "label": business.name,
                     "value": " · ".join(x for x in (business.address, business.city, business.phone) if x)})
    data = {
        "formatVersion": 1,
        "passTypeIdentifier": settings.APPLE_PASS_TYPE_ID,
        "serialNumber": card.serial,
        "teamIdentifier": settings.APPLE_TEAM_ID,
        "organizationName": business.name,
        "description": f"Tarjeta de fidelización {business.name}",
        "logoText": business.name,
        "foregroundColor": design.rgb_css(business.text_color),
        "labelColor": design.rgb_css(business.text_color),
        "backgroundColor": design.rgb_css(business.primary_color),
        "webServiceURL": web_service_url(),
        "authenticationToken": auth_token(card.serial),
        "barcodes": [{"format": "PKBarcodeFormatQR", "message": payload, "messageEncoding": "iso-8859-1",
                      "altText": card.serial[-6:]}],
        "storeCard": {"headerFields": [header], "secondaryFields": secondary, "auxiliaryFields": aux,
                      "backFields": back},
        "sharingProhibited": True,
    }
    if card.expires_at:
        data["expirationDate"] = card.expires_at.isoformat()
    if card.status.value != "active":
        data["voided"] = True
    return data


def build_pkpass(db: Session, card: LoyaltyCard) -> bytes:
    s = signer()
    business = db.get(Business, card.business_id)
    files: dict[str, bytes] = {
        "pass.json": json.dumps(pass_json(db, card, business), ensure_ascii=False).encode(),
        **design.logo_variants(business.logo_path, business.name, business.text_color, business.primary_color),
        "strip.png": design.strip_image(card, business.primary_color, business.secondary_color,
                                        business.text_color, 1, business.card_image_path),
        "strip@2x.png": design.strip_image(card, business.primary_color, business.secondary_color,
                                           business.text_color, 2, business.card_image_path),
    }
    manifest = json.dumps({n: hashlib.sha1(b).hexdigest() for n, b in files.items()}).encode()
    signature = sign_manifest(manifest, s)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content)
        z.writestr("manifest.json", manifest)
        z.writestr("signature", signature)
    return buf.getvalue()


def sign_manifest(manifest: bytes, s: Signer) -> bytes:
    """Detached PKCS#7 (CMS) signature with the pass certificate, including the WWDR intermediate."""
    return (
        pkcs7.PKCS7SignatureBuilder()
        .set_data(manifest)
        .add_signer(s.cert, s.key, hashes.SHA256())
        .add_certificate(s.wwdr)
        .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary])
    )


def ensure_pass(db: Session, card: LoyaltyCard) -> WalletPass:
    wp = db.scalar(select(WalletPass).where(WalletPass.card_id == card.id, WalletPass.platform == "apple"))
    if not wp:
        wp = WalletPass(tenant_id=card.tenant_id, card_id=card.id, platform="apple", serial_number=card.serial,
                        auth_token_hash=sha256_hex(auth_token(card.serial)))
        db.add(wp)
        db.flush()
    return wp


# ---------------------------------------------------------------- APNs push
def push_update(db: Session, wp: WalletPass, transport: httpx.BaseTransport | None = None) -> dict:
    """Tell every registered device that the pass changed; the device then fetches the new pass."""
    if not is_configured():
        return {"sent": 0, "error": "not_configured"}
    regs = db.scalars(select(WalletDeviceRegistration).where(WalletDeviceRegistration.pass_id == wp.id)).all()
    if not regs:
        return {"sent": 0}
    sent, errors = 0, []
    client_kwargs = {"http2": True, "timeout": 10}
    if transport:
        client_kwargs = {"transport": transport, "timeout": 10}
    else:
        cert_kwargs = (settings.APPLE_PASS_CERT_PATH, settings.APPLE_PASS_KEY_PATH, settings.APPLE_PASS_KEY_PASSWORD)
        client_kwargs["cert"] = cert_kwargs if settings.APPLE_PASS_KEY_PASSWORD else cert_kwargs[:2]
    with httpx.Client(**client_kwargs) as c:
        for reg in regs:
            r = c.post(f"{settings.APPLE_APNS_HOST}/3/device/{reg.push_token}", content=b"{}",
                       headers={"apns-topic": settings.APPLE_PASS_TYPE_ID, "apns-push-type": "background",
                                "apns-priority": "5"})
            if r.status_code == 200:
                sent += 1
            elif r.status_code == 410:  # device token no longer valid
                db.delete(reg)
            else:
                errors.append(f"{r.status_code}: {r.text[:120]}")
    wp.last_pushed_at = datetime.now(UTC)
    wp.last_error = "; ".join(errors) or None
    return {"sent": sent, "errors": errors}
