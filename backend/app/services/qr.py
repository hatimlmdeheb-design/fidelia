"""QR codes.

Personal QR payload: ``F1.<public_id>.<sig>``
  * public_id: 128 random bits (base32, no personal data, no balance)
  * sig: truncated HMAC-SHA256 so forged codes are rejected before hitting the database
The payload only identifies a card. Balances change exclusively through authenticated,
permission-checked, server-validated staff operations.
"""

import base64
import io
import secrets

import qrcode
from qrcode.image.svg import SvgPathImage

from app.core.config import settings
from app.core.security import sign, verify_signature

PREFIX = "F1"
_PURPOSE = "qr-card"


def new_public_id() -> str:
    return base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=")  # 26 chars


def card_payload(public_id: str) -> str:
    return f"{PREFIX}.{public_id}.{sign(_PURPOSE, public_id, 12)}"


def parse_card_payload(payload: str) -> str | None:
    """Return the public id if the payload is well-formed and correctly signed, else None."""
    payload = (payload or "").strip()
    # accept a full URL too (wallet barcodes may embed https://…/c/<payload>)
    if "/" in payload:
        payload = payload.rstrip("/").rsplit("/", 1)[-1]
    parts = payload.split(".")
    if len(parts) != 3 or parts[0] != PREFIX or len(parts[1]) != 26:
        return None
    if not verify_signature(_PURPOSE, parts[1], parts[2], 12):
        return None
    return parts[1]


def registration_url(slug: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}/r/{slug}"


def png(data: str, box_size: int = 12, border: int = 2) -> bytes:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=box_size, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def svg(data: str) -> bytes:
    img = qrcode.make(data, image_factory=SvgPathImage, error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()
