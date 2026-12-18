"""Signed public links (no login): customer card page and one-click unsubscribe."""

import uuid

from app.core.config import settings
from app.core.security import sign


def card_access_key(serial: str) -> str:
    return sign("card-access", serial, 18)


def card_url(serial: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}/tarjeta/{serial}?k={card_access_key(serial)}"


def unsubscribe_token(customer_id: uuid.UUID, channel: str) -> str:
    return sign("unsubscribe", f"{customer_id}:{channel}", 16)


def unsubscribe_url(customer_id: uuid.UUID, channel: str) -> str:
    return (f"{settings.PUBLIC_BASE_URL}/baja?c={customer_id}&ch={channel}"
            f"&t={unsubscribe_token(customer_id, channel)}")
