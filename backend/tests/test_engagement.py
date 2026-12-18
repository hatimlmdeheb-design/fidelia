"""Wallets, consents, campaigns, automations, Stripe webhooks."""

import datetime as dt
import io
import json
import subprocess
import time
import uuid
import zipfile

import jwt
import pytest
import stripe
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import select

from app.core.config import settings
from app.core.db import SessionLocal, set_rls
from app.models import AutomationExecution, CommunicationLog, Plan, Subscription, Tenant
from app.services.messaging import providers
from tests.conftest import Api, card_qr, create_business, owner_client, register_customer


# ---------------------------------------------------------------- helpers
class RecordingEmail(providers.Provider):
    """Test double standing in for an SMTP server (records what would be delivered)."""
    name, channel = "test-smtp", "email"

    def __init__(self):
        self.sent = []

    def is_configured(self):
        return True

    def send(self, msg):
        if "@negocio." in msg.to:  # staff invitations are not customer communications
            return providers.SendResult(self.name, "invite")
        self.sent.append(msg)
        return providers.SendResult(self.name, f"msg-{len(self.sent)}")


def _cert(subject: str, issuer_key=None, issuer_name=None, ca=False):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
    builder = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer_name or name)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(dt.datetime.now(dt.UTC) - dt.timedelta(days=1))
               .not_valid_after(dt.datetime.now(dt.UTC) + dt.timedelta(days=30))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    cert = builder.sign(issuer_key or key, hashes.SHA256())
    return key, cert


@pytest.fixture
def apple_config(tmp_path, monkeypatch):
    ca_key, ca_cert = _cert("[TEST] WWDR", ca=True)
    key, cert = _cert("[TEST] Pass Type ID", ca_key, ca_cert.subject)
    paths = {}
    for n, data in (("wwdr.pem", ca_cert.public_bytes(serialization.Encoding.PEM)),
                    ("pass.pem", cert.public_bytes(serialization.Encoding.PEM)),
                    ("pass.key", key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))):
        (tmp_path / n).write_bytes(data)
        paths[n] = str(tmp_path / n)
    monkeypatch.setattr(settings, "APPLE_PASS_TYPE_ID", "pass.test.fidelia")
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TEAM123456")
    monkeypatch.setattr(settings, "APPLE_PASS_CERT_PATH", paths["pass.pem"])
    monkeypatch.setattr(settings, "APPLE_PASS_KEY_PATH", paths["pass.key"])
    monkeypatch.setattr(settings, "APPLE_WWDR_CERT_PATH", paths["wwdr.pem"])
    from app.services.wallet import apple
    apple._signer_cached.cache_clear()
    return paths


# ---------------------------------------------------------------- Apple Wallet
def test_apple_pkpass_is_signed_and_verifiable(superadmin, apple_config, tmp_path):
    created = create_business(superadmin)
    reg = register_customer(created["business"]["slug"])
    page = Api().get(f"/api/v1/public/cards/{reg['serial']}", params={"k": reg["access_key"]}).json()
    assert page["wallet"]["apple"]["available"] is True
    r = Api().get(f"/api/v1/public/cards/{reg['serial']}/wallet/apple.pkpass", params={"k": reg["access_key"]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/vnd.apple.pkpass"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"pass.json", "manifest.json", "signature", "icon.png", "logo.png", "strip@2x.png"} <= names
    pj = json.loads(z.read("pass.json"))
    assert pj["serialNumber"] == reg["serial"] and pj["passTypeIdentifier"] == "pass.test.fidelia"
    assert pj["storeCard"]["headerFields"][0]["value"] == "1/8"
    assert pj["barcodes"][0]["message"].startswith("F1.")
    manifest = json.loads(z.read("manifest.json"))
    import hashlib
    for n, h in manifest.items():
        assert hashlib.sha1(z.read(n)).hexdigest() == h
    (tmp_path / "manifest.json").write_bytes(z.read("manifest.json"))
    (tmp_path / "signature").write_bytes(z.read("signature"))
    out = subprocess.run(["openssl", "cms", "-verify", "-binary", "-inform", "DER", "-in", str(tmp_path / "signature"),
                          "-content", str(tmp_path / "manifest.json"), "-CAfile", apple_config["wwdr.pem"],
                          "-purpose", "any", "-out", "/dev/null"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_apple_web_service_flow(superadmin, apple_config, monkeypatch):
    from app.services.wallet import apple
    from app.services.wallet.apple import auth_token

    pushes = []
    monkeypatch.setattr(apple, "push_update", lambda db, wp, transport=None: pushes.append(wp.id) or {"sent": 1})

    created = create_business(superadmin)
    owner = owner_client(created)
    reg = register_customer(created["business"]["slug"])
    Api().get(f"/api/v1/public/cards/{reg['serial']}/wallet/apple.pkpass", params={"k": reg["access_key"]})
    base = "/api/wallet/apple/v1"
    pt, serial, dev = "pass.test.fidelia", reg["serial"], "device-abc"
    auth = {"Authorization": f"ApplePass {auth_token(serial)}"}
    a = Api()
    assert a.post(f"{base}/devices/{dev}/registrations/{pt}/{serial}", {"pushToken": "tok"},
                  headers={"Authorization": "ApplePass wrong"}).status_code == 401
    assert a.post(f"{base}/devices/{dev}/registrations/{pt}/{serial}", {"pushToken": "tok"}, headers=auth).status_code == 201
    assert a.post(f"{base}/devices/{dev}/registrations/{pt}/{serial}", {"pushToken": "tok"}, headers=auth).status_code == 200
    lst = a.get(f"{base}/devices/{dev}/registrations/{pt}").json()
    assert lst["serialNumbers"] == [serial]
    tag = lst["lastUpdated"]
    assert a.get(f"{base}/devices/{dev}/registrations/{pt}", params={"passesUpdatedSince": tag}).status_code == 204
    time.sleep(1.1)
    cid = owner.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()["card_id"]
    owner.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1})  # card changes → listed again
    assert a.get(f"{base}/devices/{dev}/registrations/{pt}", params={"passesUpdatedSince": tag}).json()["serialNumbers"] == [serial]
    assert pushes, "a stamp must trigger an APNs update for registered devices"
    r = a.get(f"{base}/passes/{pt}/{serial}", headers=auth)
    assert r.status_code == 200 and "Last-Modified" in r.headers
    assert a.get(f"{base}/passes/{pt}/{serial}", headers={**auth, "If-Modified-Since": r.headers["Last-Modified"]}).status_code == 304
    assert a.delete(f"{base}/devices/{dev}/registrations/{pt}/{serial}", headers=auth).status_code == 200


def test_apple_push_uses_apns(superadmin, apple_config):
    import httpx

    from app.models import LoyaltyCard, WalletDeviceRegistration, WalletPass
    from app.services.wallet import apple

    created = create_business(superadmin)
    reg = register_customer(created["business"]["slug"])
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200)

    with SessionLocal() as db:
        set_rls(db, bypass=True)
        card = db.scalar(select(LoyaltyCard).where(LoyaltyCard.serial == reg["serial"]))
        wp = apple.ensure_pass(db, card)
        db.add(WalletDeviceRegistration(tenant_id=card.tenant_id, pass_id=wp.id, device_library_id="d1", push_token="PT1"))
        db.flush()
        res = apple.push_update(db, wp, transport=httpx.MockTransport(handler))
    assert res["sent"] == 1
    assert seen[0].url.path == "/3/device/PT1" and seen[0].headers["apns-topic"] == "pass.test.fidelia"


# ---------------------------------------------------------------- Google Wallet
def test_google_save_link_is_valid_signed_jwt(superadmin, tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sa = {"type": "service_account", "client_email": "wallet@test-project.iam.gserviceaccount.com",
          "private_key": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()).decode(),
          "token_uri": "https://oauth2.googleapis.com/token"}
    (tmp_path / "sa.json").write_text(json.dumps(sa))
    monkeypatch.setattr(settings, "GOOGLE_WALLET_ISSUER_ID", "3388000000000000000")
    monkeypatch.setattr(settings, "GOOGLE_WALLET_SERVICE_ACCOUNT_FILE", str(tmp_path / "sa.json"))
    from app.services.wallet import google
    google._service_account.cache_clear()

    created = create_business(superadmin)
    reg = register_customer(created["business"]["slug"])
    page = Api().get(f"/api/v1/public/cards/{reg['serial']}", params={"k": reg["access_key"]}).json()
    url = page["wallet"]["google"]["url"]
    assert url.startswith("https://pay.google.com/gp/v/save/")
    claims = jwt.decode(url.rsplit("/", 1)[1], key.public_key(), algorithms=["RS256"], audience="google")
    assert claims["typ"] == "savetowallet" and claims["origins"] == ["https://app.test"]
    obj = claims["payload"]["loyaltyObjects"][0]
    cls = claims["payload"]["loyaltyClasses"][0]
    assert obj["classId"] == cls["id"] and obj["id"].startswith("3388000000000000000.card_")
    assert obj["barcode"]["value"].startswith("F1.") and obj["loyaltyPoints"]["balance"]["string"] == "1/8"


# ---------------------------------------------------------------- consents & campaigns
def test_campaign_respects_consent_and_unsubscribe(superadmin):
    rec = RecordingEmail()
    providers.set_provider("email", rec)
    created = create_business(superadmin)
    owner = owner_client(created)
    slug = created["business"]["slug"]
    yes = register_customer(slug, name="Sí Consiente", email="si@cliente.example.com", consent_email=True)
    register_customer(slug, name="No Consiente", email="no@cliente.example.com", consent_email=False)

    c = owner.post("/api/v1/campaigns", {"name": "Vuelve", "channel": "email", "template_key": "winback",
                                         "subject": "Te echamos de menos, {nombre}",
                                         "body": "¡Hola, {nombre}! Esta semana tienes un {descuento} en {negocio}.",
                                         "variables": {"descuento": "15%"}}).json()
    preview = owner.post(f"/api/v1/campaigns/{c['id']}/preview").json()
    assert preview == {"total": 2, "eligible": 1, "skipped_no_consent": 1}
    r = owner.post(f"/api/v1/campaigns/{c['id']}/send", {})
    assert r.status_code == 200
    detail = owner.get(f"/api/v1/campaigns/{c['id']}").json()
    assert detail["status"] == "sent" and detail["recipients"] == {"sent": 1, "skipped_no_consent": 1}
    assert len(rec.sent) == 1
    msg = rec.sent[0]
    assert msg.to == "si@cliente.example.com" and "15%" in msg.body and "Sí" in msg.subject
    assert "List-Unsubscribe" in msg.headers

    # one-click unsubscribe from the link in the email
    link = msg.headers["List-Unsubscribe"].strip("<>")
    from urllib.parse import parse_qs, urlparse
    q = {k: v[0] for k, v in parse_qs(urlparse(link).query).items()}
    assert Api().post("/api/v1/public/unsubscribe", {"c": q["c"], "ch": q["ch"], "t": "malo"}).status_code == 400
    assert Api().post("/api/v1/public/unsubscribe", q).json()["ok"] is True

    c2 = owner.post("/api/v1/campaigns", {"name": "Otra", "channel": "email", "body": "Hola {nombre}"}).json()
    owner.post(f"/api/v1/campaigns/{c2['id']}/send", {})
    assert len(rec.sent) == 1  # nobody else is eligible now
    customer = owner.get("/api/v1/customers", params={"q": "si@"}).json()["items"][0]
    hist = owner.get(f"/api/v1/customers/{customer['id']}").json()["consent_history"]
    assert [h["granted"] for h in hist if h["channel"] == "email"] == [False, True]
    assert hist[0]["source"] == "unsubscribe_link" and hist[1]["version"]
    assert yes["created"]


def test_campaign_without_provider_fails_visibly(superadmin):
    created = create_business(superadmin)
    owner = owner_client(created)
    register_customer(created["business"]["slug"], consent_email=True)
    c = owner.post("/api/v1/campaigns", {"name": "X", "channel": "email", "body": "Hola"}).json()
    owner.post(f"/api/v1/campaigns/{c['id']}/send", {})
    d = owner.get(f"/api/v1/campaigns/{c['id']}").json()
    assert d["status"] == "failed" and d["recipients"] == {"failed": 1}
    assert "Email no configurado" in d["errors"][0]["error"]


def test_marketing_blocked_on_starter_plan(superadmin):
    created = create_business(superadmin, plan_code="starter")
    owner = owner_client(created)
    r = owner.post("/api/v1/campaigns", {"name": "X", "channel": "email", "body": "Hola"})
    assert r.status_code == 402 and r.json()["error"]["code"] == "feature_unavailable"


def test_sms_requires_multichannel(superadmin):
    created = create_business(superadmin, plan_code="business")
    owner = owner_client(created)
    c = owner.post("/api/v1/campaigns", {"name": "X", "channel": "sms", "body": "Hola"}).json()
    r = owner.post(f"/api/v1/campaigns/{c['id']}/send", {})
    assert r.status_code == 402


def test_twilio_provider_real_request_format():
    import httpx

    from app.services.messaging.providers import OutboundMessage, SendError, TwilioSMS

    reqs = []

    def handler(request):
        reqs.append(request)
        if b"To=%2B34000" in request.content:
            return httpx.Response(400, json={"code": 21211, "message": "Invalid 'To' Phone Number"})
        return httpx.Response(201, json={"sid": "SM123"})

    settings_backup = (settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN, settings.TWILIO_FROM)
    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN, settings.TWILIO_FROM = "AC1", "tok", "+34900000000"
    try:
        p = TwilioSMS(transport=httpx.MockTransport(handler))
        assert p.send(OutboundMessage(to="+34612345678", body="hola")).message_id == "SM123"
        assert reqs[0].url.path == "/2010-04-01/Accounts/AC1/Messages.json"
        with pytest.raises(SendError) as e:
            p.send(OutboundMessage(to="+34000", body="x"))
        assert e.value.permanent
    finally:
        settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN, settings.TWILIO_FROM = settings_backup


# ---------------------------------------------------------------- automations
def test_welcome_automation_runs_once_per_event(superadmin):
    rec = RecordingEmail()
    providers.set_provider("email", rec)
    created = create_business(superadmin)
    owner = owner_client(created)
    rules = owner.get("/api/v1/automations").json()["items"]
    welcome = next(r for r in rules if r["trigger"] == "customer_registered")
    r = owner.put(f"/api/v1/automations/{welcome['id']}", {**{k: welcome[k] for k in (
        "name", "trigger", "trigger_config", "actions", "max_per_customer")}, "is_active": True})
    assert r.status_code == 200
    register_customer(created["business"]["slug"], name="Ana Nueva", consent_email=True)
    assert len(rec.sent) == 1 and "Ana" in rec.sent[0].body
    # draining the outbox again must not re-run the automation
    from app.worker.tasks import drain_outbox
    from app.models import OutboxEvent
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        for ev in db.scalars(select(OutboxEvent)):
            ev.processed_at = None
        db.commit()
    drain_outbox()
    assert len(rec.sent) == 1
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        ex = db.scalars(select(AutomationExecution)).all()
        assert len(ex) == 1 and ex[0].status == "done"


def test_reward_automation_and_gift_stamps(superadmin):
    created = create_business(superadmin)
    owner = owner_client(created)
    r = owner.post("/api/v1/automations", {"name": "Regalo bienvenida extra", "trigger": "customer_registered",
                                           "actions": [{"type": "add_stamps", "amount": 2}]})
    assert r.status_code == 201, r.text
    reg = register_customer(created["business"]["slug"])
    card = Api().get(f"/api/v1/public/cards/{reg['serial']}", params={"k": reg["access_key"]}).json()
    assert card["stamps_balance"] == 3  # 1 welcome + 2 from automation, through the ledger
    bad = owner.post("/api/v1/automations", {"name": "x", "trigger": "customer_registered",
                                             "actions": [{"type": "add_stamps", "amount": 500}]})
    assert bad.status_code == 422


def test_inactive_customers_daily_automation(superadmin):
    rec = RecordingEmail()
    providers.set_provider("email", rec)
    created = create_business(superadmin)
    owner = owner_client(created)
    r = owner.post("/api/v1/automations", {"name": "Inactivos", "trigger": "inactive_days", "trigger_config": {"days": 30},
                                           "actions": [{"type": "add_tag", "tag": "inactivo"},
                                                       {"type": "send_message", "channel": "email",
                                                        "template_key": "winback", "variables": {"descuento": "10%"}}]})
    assert r.status_code == 201
    register_customer(created["business"]["slug"], consent_email=True)
    from app.models import Customer
    from app.services.automation import run_daily_for_tenant
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        c = db.scalar(select(Customer))
        c.created_at = dt.datetime.now(dt.UTC) - dt.timedelta(days=32)
        db.commit()
    for _ in range(2):  # running twice the same day sends once
        with SessionLocal() as db:
            run_daily_for_tenant(db, uuid.UUID(created["tenant_id"]))
            db.commit()
    assert len(rec.sent) == 1 and "10%" in rec.sent[0].body
    assert owner.get("/api/v1/customers").json()["items"][0]["tags"] == ["inactivo"]


def test_advanced_automation_requires_plan(superadmin):
    created = create_business(superadmin, plan_code="business")
    owner = owner_client(created)
    r = owner.post("/api/v1/automations", {"name": "Cumple", "trigger": "birthday",
                                           "actions": [{"type": "add_tag", "tag": "cumple"}]})
    assert r.status_code == 402


# ---------------------------------------------------------------- Stripe
def _signed(payload: dict, secret: str) -> tuple[bytes, str]:
    body = json.dumps(payload).encode()
    ts = int(time.time())
    sig = stripe.WebhookSignature._compute_signature(f"{ts}.{body.decode()}", secret)
    return body, f"t={ts},v1={sig}"


def test_stripe_webhook_signature_and_subscription_sync(superadmin, monkeypatch):
    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    created = create_business(superadmin, plan_code="starter")
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        db.scalar(select(Plan).where(Plan.code == "business")).stripe_price_id = "price_business"
        db.commit()
    a = Api()
    event = {"id": "evt_1", "object": "event", "type": "customer.subscription.updated", "data": {"object": {
        "id": "sub_123", "object": "subscription", "customer": "cus_9", "status": "active",
        "metadata": {"tenant_id": created["tenant_id"]}, "cancel_at_period_end": False,
        "items": {"data": [{"price": {"id": "price_business"}, "current_period_start": int(time.time()),
                            "current_period_end": int(time.time()) + 2592000}]}}}}
    body, sig = _signed(event, "whsec_test")
    bad = a.c.post("/api/v1/billing/webhook", content=body, headers={"stripe-signature": "t=1,v1=bad"})
    assert bad.status_code == 400
    ok = a.c.post("/api/v1/billing/webhook", content=body, headers={"stripe-signature": sig})
    assert ok.status_code == 200, ok.text
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        t = db.get(Tenant, uuid.UUID(created["tenant_id"]))
        sub = db.scalar(select(Subscription).where(Subscription.tenant_id == t.id))
        assert t.plan.code == "business" and sub.status.value == "active" and sub.stripe_subscription_id == "sub_123"
    overview = superadmin.get("/api/v1/platform/overview").json()
    assert overview["mrr_cents"] == 5900

    inv = {"id": "evt_2", "object": "event", "type": "invoice.paid", "data": {"object": {
        "id": "in_1", "object": "invoice", "subscription": "sub_123", "amount_paid": 5900, "currency": "eur"}}}
    body, sig = _signed(inv, "whsec_test")
    assert a.c.post("/api/v1/billing/webhook", content=body, headers={"stripe-signature": sig}).status_code == 200
    costs = superadmin.get("/api/v1/platform/costs").json()
    row = next(r for r in costs["tenants"] if r["tenant_id"] == created["tenant_id"])
    assert row["revenue_cents"] == 5900 and costs["missing_prices"] == ["email_sent", "sms_sent", "whatsapp_sent"]


def test_platform_health_and_integrations(superadmin):
    h = superadmin.get("/api/v1/platform/health").json()
    assert h["postgres"]["ok"] and h["redis"]["ok"]
    assert h["integrations"]["apple"]["configured"] is False and "APPLE_PASS_TYPE_ID" in h["integrations"]["apple"]["missing"]
    assert h["integrations"]["messaging_email"]["configured"] is False


def test_communication_log_and_cost_accounting(superadmin):
    rec = RecordingEmail()
    providers.set_provider("email", rec)
    superadmin.post("/api/v1/platform/costs/prices", {"provider": "ses", "metric": "email_sent", "unit_cost_micros": 100})
    created = create_business(superadmin)
    owner = owner_client(created)
    register_customer(created["business"]["slug"], consent_email=True)
    c = owner.post("/api/v1/campaigns", {"name": "X", "channel": "email", "body": "Hola {nombre}"}).json()
    owner.post(f"/api/v1/campaigns/{c['id']}/send", {})
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        log = db.scalar(select(CommunicationLog))
        assert log.status == "sent" and log.cost_micros == 100
    costs = superadmin.get("/api/v1/platform/costs").json()
    row = next(r for r in costs["tenants"] if r["tenant_id"] == created["tenant_id"])
    assert row["usage"]["email_sent"]["quantity"] == 1
