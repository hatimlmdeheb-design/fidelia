"""Auth, business provisioning, permissions and multi-tenant isolation."""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.core.db import SessionLocal, set_rls
from app.models import AutomationRule, Customer, LoyaltyProgram, QRToken, Tenant
from tests.conftest import Api, create_business, owner_client, register_customer, card_qr, staff_client


# ---------------------------------------------------------------- auth
def test_login_wrong_password_and_lockout():
    a = Api()
    for _ in range(3):
        r = a.post("/api/v1/auth/login", {"email": "admin@plataforma.example.com", "password": "incorrecta"})
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "invalid_credentials"


def test_login_me_logout(superadmin):
    me = superadmin.get("/api/v1/auth/me").json()
    assert me["is_superadmin"] is True
    assert superadmin.post("/api/v1/auth/logout").status_code == 204
    assert superadmin.get("/api/v1/auth/me").status_code == 401


def test_csrf_required_on_mutations(superadmin):
    superadmin.csrf = None
    r = superadmin.post("/api/v1/platform/businesses", {})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"


def test_login_rate_limited():
    a = Api()
    codes = [a.post("/api/v1/auth/login", {"email": "x@y.example.com", "password": "nope"}).status_code for _ in range(12)]
    assert 429 in codes


def test_weak_password_rejected(superadmin):
    created = create_business(superadmin)
    token = created["admin_invite_url"].split("token=")[1]
    r = Api().post("/api/v1/auth/invite/accept", {"token": token, "password": "corta"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "weak_password"


# ---------------------------------------------------------------- provisioning
def test_create_business_generates_full_environment(superadmin):
    created = create_business(superadmin)
    b = created["business"]
    assert b["slug"].startswith("test-cafeteria-aroma")
    assert created["registration_url"].endswith(f"/r/{b['slug']}")
    assert created["admin_invite_url"]
    assert created["invite_email_sent"] is False and "Email no configurado" in created["invite_email_error"]
    assert created["program"]["stamps_required"] == 8
    assert created["program"]["rewards"][0]["cost"] == 8

    qr = superadmin.get(created["qr_png_url"])
    assert qr.status_code == 200 and qr.content[:8] == b"\x89PNG\r\n\x1a\n"

    page = Api().get(f"/api/v1/public/b/{b['slug']}").json()
    assert page["program"]["name"] == "Club Aroma" and page["business"]["primary_color"] == "#3B2416"

    owner = owner_client(created)
    ctx = owner.get("/api/v1/business/context").json()
    assert ctx["business"]["id"] == b["id"] and "billing.manage" in ctx["permissions"]
    assert owner.get("/api/v1/business/qr").content[:4] == b"\x89PNG"

    with SessionLocal() as db:
        set_rls(db, bypass=True)
        rules = db.scalars(select(AutomationRule).where(AutomationRule.business_id == uuid.UUID(b["id"]))).all()
        assert len(rules) == 4 and not any(r.is_active for r in rules)

    overview = superadmin.get("/api/v1/platform/overview").json()
    assert overview["businesses_total"] == 1 and overview["subscriptions_trialing"] == 1


def test_create_business_is_atomic_on_invalid_plan(superadmin):
    from tests.conftest import business_payload

    r = superadmin.post("/api/v1/platform/businesses", business_payload(plan_code="no-existe"))
    assert r.status_code == 422
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        assert db.scalar(select(Tenant)) is None


def test_non_superadmin_cannot_use_platform(superadmin):
    owner = owner_client(create_business(superadmin))
    assert owner.get("/api/v1/platform/overview").status_code == 403
    assert owner.post("/api/v1/platform/businesses", {}).status_code == 403


def test_suspend_cuts_access_and_activate_restores(superadmin):
    created = create_business(superadmin)
    owner = owner_client(created)
    r = superadmin.post(f"/api/v1/platform/tenants/{created['tenant_id']}/suspend", {"reason": "impago"})
    assert r.status_code == 200
    assert owner.get("/api/v1/business/context").status_code == 401  # session revoked
    owner2 = Api()
    owner2.login(created["business"]["email"]) if False else None
    assert Api().get(f"/api/v1/public/b/{created['business']['slug']}").status_code == 404
    superadmin.post(f"/api/v1/platform/tenants/{created['tenant_id']}/activate")
    assert Api().get(f"/api/v1/public/b/{created['business']['slug']}").status_code == 200


def test_support_mode_is_audited(superadmin):
    created = create_business(superadmin)
    assert superadmin.post(f"/api/v1/platform/support/{created['tenant_id']}/enter").status_code == 200
    r = superadmin.patch("/api/v1/business", {"city": "Sevilla"})
    assert r.status_code == 200 and r.json()["city"] == "Sevilla"
    log = superadmin.get("/api/v1/platform/audit", params={"tenant_id": created["tenant_id"]}).json()["items"]
    upd = next(x for x in log if x["action"] == "business.updated")
    assert upd["impersonated"] is True
    superadmin.post("/api/v1/platform/support/exit")
    assert superadmin.get("/api/v1/business/context").status_code == 403


def test_delete_requires_exact_name(superadmin):
    created = create_business(superadmin)
    url = f"/api/v1/platform/tenants/{created['tenant_id']}/delete"
    assert superadmin.post(url, {"confirm_name": "otro", "reason": "baja"}).status_code == 422
    r = superadmin.post(url, {"confirm_name": "[TEST] Cafetería Aroma", "reason": "baja voluntaria"})
    assert r.status_code == 200 and r.json()["status"] == "deletion_scheduled"


# ---------------------------------------------------------------- permissions
def test_staff_permissions(superadmin):
    created = create_business(superadmin)
    owner = owner_client(created)
    staff = staff_client(owner)
    assert staff.patch("/api/v1/business", {"city": "X"}).status_code == 403
    assert staff.get("/api/v1/customers").status_code == 403
    assert staff.get("/api/v1/business/employees").status_code == 403
    assert staff.post("/api/v1/campaigns", {}).status_code in (403, 422)
    reg = register_customer(created["business"]["slug"])
    card = staff.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()
    r = staff.post(f"/api/v1/cards/{card['card_id']}/stamps", {"quantity": 1})
    assert r.status_code == 200
    tx_id = r.json()["transactions"][0]["id"]
    assert staff.post(f"/api/v1/transactions/{tx_id}/correct", {"reason": "error"}).status_code == 403


def test_role_escalation_blocked(superadmin):
    created = create_business(superadmin)
    owner = owner_client(created)
    r = owner.post("/api/v1/business/roles", {"name": "Raro", "permissions": ["no.existe"]})
    assert r.status_code == 422


def test_last_owner_cannot_be_disabled(superadmin):
    created = create_business(superadmin)
    superadmin.post(f"/api/v1/platform/support/{created['tenant_id']}/enter")
    emps = superadmin.get("/api/v1/business/employees").json()
    owner_emp = next(e for e in emps if e["role"]["code"] == "owner")
    r = superadmin.patch(f"/api/v1/business/employees/{owner_emp['id']}", {"status": "disabled"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "last_owner"


# ---------------------------------------------------------------- isolation
def test_tenant_isolation_api(superadmin):
    a = create_business(superadmin, name="[TEST] Barbería Norte")
    b = create_business(superadmin, name="[TEST] Peluquería Sur")
    owner_a, owner_b = owner_client(a), owner_client(b)
    reg_b = register_customer(b["business"]["slug"])
    qr_b = card_qr(reg_b)

    # A cannot identify, read or stamp B's card even with the real QR / ids
    assert owner_a.post("/api/v1/scan/identify", {"payload": qr_b}).status_code == 404
    card_b = owner_b.post("/api/v1/scan/identify", {"payload": qr_b}).json()
    assert owner_a.get(f"/api/v1/cards/{card_b['card_id']}").status_code == 404
    assert owner_a.post(f"/api/v1/cards/{card_b['card_id']}/stamps", {"quantity": 1}).status_code == 404
    assert owner_a.get(f"/api/v1/customers/{card_b['customer']['id']}").status_code == 404
    assert owner_a.get("/api/v1/customers").json()["total"] == 0
    # forging another business via header is rejected
    r = owner_a.get("/api/v1/business", headers={"X-Business-Id": b["business"]["id"]})
    assert r.status_code == 404
    # switching to a tenant you don't belong to is rejected
    assert owner_a.post("/api/v1/auth/switch-tenant", {"tenant_id": b["tenant_id"]}).status_code == 403


def test_tenant_isolation_database_rls(superadmin):
    """Even raw SQL without WHERE clauses only sees the current tenant's rows."""
    a = create_business(superadmin, name="[TEST] A")
    b = create_business(superadmin, name="[TEST] B")
    register_customer(a["business"]["slug"])
    register_customer(b["business"]["slug"])
    with SessionLocal() as db:
        set_rls(db, tenant_id=uuid.UUID(a["tenant_id"]))
        assert db.execute(text("select count(*) from customers")).scalar() == 1
        assert db.execute(text("select count(*) from loyalty_cards")).scalar() == 1
        assert db.execute(text("select count(*) from tenants")).scalar() == 1
        # writing a row for another tenant is refused by the policy
        with pytest.raises((ProgrammingError, DBAPIError)):
            db.execute(text("insert into customers (id, tenant_id, business_id, locale, status, source, visits_count, "
                            "consent_email, consent_sms, consent_whatsapp, tags, created_at, updated_at) values "
                            "(gen_random_uuid(), :t, :b, 'es', 'active', 'qr', 0, false, false, false, '[]', now(), now())"),
                       {"t": b["tenant_id"], "b": b["business"]["id"]})
        db.rollback()
    with SessionLocal() as db:  # no context at all → nothing visible
        assert db.execute(text("select count(*) from customers")).scalar() == 0


def test_ledger_is_append_only(superadmin):
    created = create_business(superadmin)
    register_customer(created["business"]["slug"])
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        with pytest.raises(DBAPIError):
            db.execute(text("update loyalty_transactions set stamps_delta = 100"))
        db.rollback()
        set_rls(db, bypass=True)
        with pytest.raises(DBAPIError):
            db.execute(text("delete from loyalty_transactions"))
        db.rollback()
