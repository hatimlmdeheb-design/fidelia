from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import LoyaltyCard
from app.services.wallet import apple, google


def configuration() -> dict:
    return {
        "apple": {"configured": apple.is_configured(), "missing": apple.missing()},
        "google": {"configured": google.is_configured(), "missing": google.missing()},
    }


def public_links(db: Session, card: LoyaltyCard, access_key: str) -> dict:
    out = {"apple": {"available": False, "url": None}, "google": {"available": False, "url": None}}
    if card.status.value != "active":
        return out
    if apple.is_configured():
        out["apple"] = {"available": True,
                        "url": f"{settings.API_BASE_URL}/api/v1/public/cards/{card.serial}/wallet/apple.pkpass?k={access_key}"}
    if google.is_configured():
        try:
            google.ensure_pass(db, card)
            out["google"] = {"available": True, "url": google.save_link(db, card)}
        except Exception as exc:  # misconfigured key etc.: report it, don't hide it
            out["google"] = {"available": False, "url": None, "error": str(exc)[:200]}
    return out
