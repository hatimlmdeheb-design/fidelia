"""Messaging providers. Real integrations only: if credentials are missing, `send` raises
NotConfigured and the caller records the failure. Nothing is ever pretended to be sent."""

import base64
import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import make_msgid

import httpx

from app.core.config import settings

log = logging.getLogger("app.messaging")


class NotConfigured(Exception):
    pass


class SendError(Exception):
    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent  # permanent errors are not retried (invalid number, etc.)


@dataclass
class OutboundMessage:
    to: str
    body: str
    subject: str | None = None
    html: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    # WhatsApp template: {"name": "promo_1", "language": "es", "parameters": ["María", "15%"]}
    whatsapp_template: dict | None = None
    from_name: str | None = None


@dataclass
class SendResult:
    provider: str
    message_id: str | None


class Provider:
    name = "base"
    channel = ""

    def is_configured(self) -> bool:
        raise NotImplementedError

    def missing(self) -> list[str]:
        return []

    def send(self, msg: OutboundMessage) -> SendResult:
        raise NotImplementedError


# ---------------------------------------------------------------- email (SMTP)
class SMTPEmail(Provider):
    name = "smtp"
    channel = "email"

    def missing(self) -> list[str]:
        return [k for k in ("SMTP_HOST", "SMTP_FROM") if not getattr(settings, k)]

    def is_configured(self) -> bool:
        return not self.missing()

    def send(self, msg: OutboundMessage) -> SendResult:
        if not self.is_configured():
            raise NotConfigured(f"Email no configurado: faltan {', '.join(self.missing())}")
        em = EmailMessage()
        sender = settings.SMTP_FROM
        em["From"] = f"{msg.from_name} <{sender}>" if msg.from_name else sender
        em["To"] = msg.to
        em["Subject"] = msg.subject or settings.APP_NAME
        mid = make_msgid(domain=sender.split("@")[-1])
        em["Message-ID"] = mid
        for k, v in msg.headers.items():
            em[k] = v
        em.set_content(msg.body)
        if msg.html:
            em.add_alternative(msg.html, subtype="html")
        try:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as s:
                if settings.SMTP_STARTTLS:
                    s.starttls(context=ssl.create_default_context())
                if settings.SMTP_USERNAME:
                    s.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
                s.send_message(em)
        except smtplib.SMTPRecipientsRefused as exc:
            raise SendError(f"Destinatario rechazado: {exc}", permanent=True) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise SendError(f"Error SMTP: {exc}") from exc
        return SendResult(self.name, mid)


# ---------------------------------------------------------------- SMS (Twilio)
class TwilioSMS(Provider):
    name = "twilio"
    channel = "sms"

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport

    def missing(self) -> list[str]:
        return [k for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM") if not getattr(settings, k)]

    def is_configured(self) -> bool:
        return not self.missing()

    def send(self, msg: OutboundMessage) -> SendResult:
        if not self.is_configured():
            raise NotConfigured(f"SMS no configurado: faltan {', '.join(self.missing())}")
        sid = settings.TWILIO_ACCOUNT_SID
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        auth = base64.b64encode(f"{sid}:{settings.TWILIO_AUTH_TOKEN}".encode()).decode()
        with httpx.Client(timeout=15, transport=self._transport) as c:
            r = c.post(url, data={"To": msg.to, "From": settings.TWILIO_FROM, "Body": msg.body},
                       headers={"Authorization": f"Basic {auth}"})
        if r.status_code >= 400:
            data = _json(r)
            # 21211 invalid number, 21610 unsubscribed recipient, 21614 not mobile
            permanent = data.get("code") in (21211, 21610, 21614) or r.status_code in (400, 404)
            raise SendError(f"Twilio {r.status_code}: {data.get('message', r.text[:200])}", permanent=permanent)
        return SendResult(self.name, _json(r).get("sid"))


# ---------------------------------------------------------------- WhatsApp (Meta Cloud API)
class WhatsAppCloud(Provider):
    name = "whatsapp_cloud"
    channel = "whatsapp"

    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._transport = transport

    def missing(self) -> list[str]:
        return [k for k in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID") if not getattr(settings, k)]

    def is_configured(self) -> bool:
        return not self.missing()

    def send(self, msg: OutboundMessage) -> SendResult:
        if not self.is_configured():
            raise NotConfigured(f"WhatsApp no configurado: faltan {', '.join(self.missing())}")
        if not msg.whatsapp_template:
            # Business-initiated messages outside the 24h window must use an approved template.
            raise SendError("WhatsApp requiere una plantilla aprobada por Meta para mensajes iniciados por el negocio",
                            permanent=True)
        t = msg.whatsapp_template
        payload = {
            "messaging_product": "whatsapp",
            "to": msg.to.lstrip("+"),
            "type": "template",
            "template": {
                "name": t["name"],
                "language": {"code": t.get("language", "es")},
                "components": [
                    {"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in t.get("parameters", [])]}
                ] if t.get("parameters") else [],
            },
        }
        url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
        with httpx.Client(timeout=15, transport=self._transport) as c:
            r = c.post(url, json=payload, headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}"})
        data = _json(r)
        if r.status_code >= 400:
            err = data.get("error", {})
            raise SendError(f"WhatsApp {r.status_code}: {err.get('message', r.text[:200])}",
                            permanent=r.status_code == 400)
        msgs = data.get("messages") or [{}]
        return SendResult(self.name, msgs[0].get("id"))


def _json(r: httpx.Response) -> dict:
    try:
        return r.json()
    except ValueError:
        return {}


_registry: dict[str, Provider] = {}


def get_provider(channel: str) -> Provider:
    if channel not in _registry:
        _registry[channel] = {"email": SMTPEmail, "sms": TwilioSMS, "whatsapp": WhatsAppCloud}[channel]()
    return _registry[channel]


def set_provider(channel: str, provider: Provider) -> None:
    """Used by tests and by tenant-specific overrides."""
    _registry[channel] = provider


def provider_status() -> dict[str, dict]:
    out = {}
    for ch in ("email", "sms", "whatsapp"):
        p = get_provider(ch)
        out[ch] = {"provider": p.name, "configured": p.is_configured(), "missing": p.missing()}
    return out
