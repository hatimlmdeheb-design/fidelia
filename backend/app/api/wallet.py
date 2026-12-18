"""Apple Wallet web service (PassKit spec) + Google hero images + customer pass download.

Mounted at /api/wallet/apple/v1/... exactly as Apple devices expect (webServiceURL + /v1/...).
"""

import hmac
from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime

from fastapi import APIRouter, Body, Depends, Header, Query, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db, rls_scope, set_rls
from app.core.security import sha256_hex
from app.models import Business, LoyaltyCard, WalletDeviceRegistration, WalletPass
from app.services.wallet import apple, design

router = APIRouter(prefix="/api/wallet", tags=["wallet"])


def _pass_for(db: Session, pass_type: str, serial: str, authorization: str | None) -> tuple[WalletPass, LoyaltyCard] | None:
    if pass_type != settings.APPLE_PASS_TYPE_ID or not authorization or not authorization.startswith("ApplePass "):
        return None
    token = authorization.removeprefix("ApplePass ").strip()
    with rls_scope(db, bypass=True):
        wp = db.scalar(select(WalletPass).where(WalletPass.platform == "apple", WalletPass.serial_number == serial))
    if not wp or not wp.auth_token_hash or not hmac.compare_digest(wp.auth_token_hash, sha256_hex(token)):
        return None
    set_rls(db, tenant_id=wp.tenant_id)
    return db.get(WalletPass, wp.id), db.get(LoyaltyCard, wp.card_id)


@router.post("/apple/v1/devices/{device_id}/registrations/{pass_type}/{serial}")
def register_device(device_id: str, pass_type: str, serial: str, payload: dict = Body(...),
                    authorization: str | None = Header(None), db: Session = Depends(get_db)):
    found = _pass_for(db, pass_type, serial, authorization)
    if not found:
        return Response(status_code=401)
    wp, _ = found
    push_token = str(payload.get("pushToken", ""))[:200]
    if not push_token or len(device_id) > 128:
        return Response(status_code=400)
    existing = db.scalar(select(WalletDeviceRegistration).where(
        WalletDeviceRegistration.device_library_id == device_id, WalletDeviceRegistration.pass_id == wp.id))
    if existing:
        existing.push_token = push_token
        db.commit()
        return Response(status_code=200)
    db.add(WalletDeviceRegistration(tenant_id=wp.tenant_id, pass_id=wp.id, device_library_id=device_id,
                                    push_token=push_token))
    wp.installed = True
    db.commit()
    return Response(status_code=201)


@router.delete("/apple/v1/devices/{device_id}/registrations/{pass_type}/{serial}")
def unregister_device(device_id: str, pass_type: str, serial: str, authorization: str | None = Header(None),
                      db: Session = Depends(get_db)):
    found = _pass_for(db, pass_type, serial, authorization)
    if not found:
        return Response(status_code=401)
    wp, _ = found
    reg = db.scalar(select(WalletDeviceRegistration).where(
        WalletDeviceRegistration.device_library_id == device_id, WalletDeviceRegistration.pass_id == wp.id))
    if reg:
        db.delete(reg)
    remaining = db.scalar(select(WalletDeviceRegistration.id).where(WalletDeviceRegistration.pass_id == wp.id))
    wp.installed = bool(remaining)
    db.commit()
    return Response(status_code=200)


@router.get("/apple/v1/devices/{device_id}/registrations/{pass_type}")
def updated_serials(device_id: str, pass_type: str, passesUpdatedSince: str | None = Query(None),
                    db: Session = Depends(get_db)):
    """No auth header in Apple's spec for this call: only serials (not data) are returned."""
    if pass_type != settings.APPLE_PASS_TYPE_ID:
        return Response(status_code=404)
    with rls_scope(db, bypass=True):
        stmt = (select(LoyaltyCard.serial, LoyaltyCard.updated_at)
                .join(WalletPass, WalletPass.card_id == LoyaltyCard.id)
                .join(WalletDeviceRegistration, WalletDeviceRegistration.pass_id == WalletPass.id)
                .where(WalletDeviceRegistration.device_library_id == device_id, WalletPass.platform == "apple"))
        if passesUpdatedSince:
            try:
                since = datetime.fromtimestamp(float(passesUpdatedSince), UTC)
                stmt = stmt.where(LoyaltyCard.updated_at > since)
            except ValueError:
                pass
        rows = db.execute(stmt).all()
    if not rows:
        return Response(status_code=204)
    last = max(r.updated_at for r in rows)
    return {"serialNumbers": [r.serial for r in rows], "lastUpdated": f"{last.timestamp():.6f}"}


@router.get("/apple/v1/passes/{pass_type}/{serial}")
def latest_pass(pass_type: str, serial: str, request: Request, authorization: str | None = Header(None),
                db: Session = Depends(get_db)):
    found = _pass_for(db, pass_type, serial, authorization)
    if not found:
        return Response(status_code=401)
    wp, card = found
    last_modified = card.updated_at.astimezone(UTC).replace(microsecond=0)
    ims = request.headers.get("if-modified-since")
    if ims:
        try:
            if parsedate_to_datetime(ims) >= last_modified:
                return Response(status_code=304)
        except (TypeError, ValueError):
            pass
    data = apple.build_pkpass(db, card)
    wp.pass_version = card.version
    db.commit()
    return Response(data, media_type="application/vnd.apple.pkpass",
                    headers={"Last-Modified": format_datetime(last_modified, usegmt=True)})


@router.post("/apple/v1/log")
def device_log(payload: dict = Body(...)):
    import logging

    for line in (payload.get("logs") or [])[:20]:
        logging.getLogger("app.wallet.apple.device").warning(str(line)[:500])
    return Response(status_code=200)


@router.get("/google/hero/{serial}.png")
def google_hero(serial: str, db: Session = Depends(get_db)):
    """Public progress image for the Google pass (contains no personal data)."""
    with rls_scope(db, bypass=True):
        card = db.scalar(select(LoyaltyCard).where(LoyaltyCard.serial == serial))
        if not card:
            return Response(status_code=404)
        b = db.get(Business, card.business_id)
        img = design.strip_image(card, b.primary_color, b.secondary_color, b.text_color, 3, b.card_image_path)
    return Response(img, media_type="image/png", headers={"Cache-Control": "public, max-age=300"})
