"""Loyalty engine: registration, QR, stamps, rewards, idempotency, fraud rules, concurrency."""

import threading
import uuid

from sqlalchemy import func, select

from app.core.db import SessionLocal, set_rls
from app.models import LoyaltyTransaction, Plan
from tests.conftest import Api, card_qr, create_business, owner_client, register_customer, staff_client


def _setup(superadmin, **kw):
    created = create_business(superadmin, **kw)
    owner = owner_client(created)
    return created, owner


def test_public_registration_and_duplicates(superadmin):
    created, owner = _setup(superadmin)
    slug = created["business"]["slug"]
    reg = register_customer(slug, email="ana@cliente.example.com", phone="+34 612 345 678")
    assert reg["created"] is True and reg["card_url"].startswith("https://app.test/tarjeta/")
    again = register_customer(slug, email="ANA@cliente.example.com")
    assert again["created"] is False and again["serial"] == reg["serial"]
    by_phone = register_customer(slug, email=None, phone="612345678")
    assert by_phone["serial"] == reg["serial"]
    assert owner.get("/api/v1/customers").json()["total"] == 1


def test_registration_validation_and_honeypot(superadmin):
    created, _ = _setup(superadmin)
    slug = created["business"]["slug"]
    a = Api()
    r = a.post(f"/api/v1/public/b/{slug}/register", {"name": "X", "email": "x@cliente.example.com", "accept_terms": False})
    assert r.status_code == 422 and r.json()["error"]["code"] == "terms_required"
    r = a.post(f"/api/v1/public/b/{slug}/register", {"email": "x@cliente.example.com", "accept_terms": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "missing_fields"  # name is required
    r = a.post(f"/api/v1/public/b/{slug}/register", {"name": "Bot", "email": "b@cliente.example.com",
                                                     "accept_terms": True, "website": "http://spam"})
    assert r.status_code == 400
    r = a.post(f"/api/v1/public/b/{slug}/register", {"name": "X", "phone": "123", "accept_terms": True})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_phone"


def test_customer_card_page_requires_signature(superadmin):
    created, _ = _setup(superadmin)
    reg = register_customer(created["business"]["slug"])
    a = Api()
    assert a.get(f"/api/v1/public/cards/{reg['serial']}", params={"k": "falso"}).status_code == 404
    page = a.get(f"/api/v1/public/cards/{reg['serial']}", params={"k": reg["access_key"]}).json()
    assert page["stamps_balance"] == 1  # welcome stamp
    assert page["qr_payload"].startswith("F1.")
    assert "@" not in page["qr_payload"] and "maria" not in page["qr_payload"].lower()  # no personal data
    assert page["wallet"]["apple"]["available"] is False  # not configured → shown honestly
    assert a.get(f"/api/v1/public/cards/{reg['serial']}/qr.png", params={"k": reg["access_key"]}).content[:4] == b"\x89PNG"


def test_full_stamp_cycle_8_coffees(superadmin):
    created, owner = _setup(superadmin)
    staff = staff_client(owner)
    reg = register_customer(created["business"]["slug"])
    card = staff.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()
    cid = card["card_id"]
    assert card["stamps_balance"] == 1 and card["stamps_remaining"] == 7
    for i in range(6):
        r = staff.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1})
        assert r.status_code == 200, r.text
    assert r.json()["card"]["stamps_balance"] == 7
    r = staff.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 2})  # 9 → 1 reward + 1 carried over
    body = r.json()
    assert len(body["unlocked_rewards"]) == 1
    assert body["card"]["stamps_balance"] == 1 and len(body["card"]["available_rewards"]) == 1
    red_id = body["card"]["available_rewards"][0]["id"]

    r = staff.post(f"/api/v1/cards/{cid}/redeem", {"redemption_id": red_id})
    assert r.status_code == 200 and r.json()["redeemed"]["name"] == "Café gratis"
    r = staff.post(f"/api/v1/cards/{cid}/redeem", {"redemption_id": red_id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "reward_unavailable"

    txs = owner.get(f"/api/v1/cards/{cid}/transactions").json()["items"]
    types = [t["type"] for t in txs]
    assert types.count("stamp_added") == 7 and "reward_unlocked" in types and "reward_redeemed" in types
    assert all(t["stamps_after"] == t["stamps_before"] + t["stamps_delta"] for t in txs)

    dash = owner.get("/api/v1/stats/dashboard").json()
    assert dash["current"]["rewards_redeemed"] == 1 and dash["current"]["visits"] == 7
    assert owner.get("/api/v1/stats/series", params={"grain": "day", "days": 7}).status_code == 200


def test_idempotent_scan(superadmin):
    created, owner = _setup(superadmin)
    reg = register_customer(created["business"]["slug"])
    cid = owner.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()["card_id"]
    key = str(uuid.uuid4())
    r1 = owner.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1}, headers={"Idempotency-Key": key})
    r2 = owner.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1}, headers={"Idempotency-Key": key})
    assert r1.json()["card"]["stamps_balance"] == 2
    assert r2.json()["replayed"] is True and r2.json()["card"]["stamps_balance"] == 2
    assert owner.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1},
                      headers={"Idempotency-Key": "bad key%"}).status_code == 400


def test_cooldown_and_limits_enforced_server_side(superadmin):
    created, owner = _setup(superadmin)
    owner.patch(f"/api/v1/business/programs/{created['program']['id']}",
                {"accumulation_rules": {"cooldown_minutes": 10, "max_per_operation": 2, "max_per_day": 3}})
    staff = staff_client(owner)
    reg = register_customer(created["business"]["slug"])
    cid = staff.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()["card_id"]
    r = staff.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 3})  # manipulated quantity
    assert r.status_code == 422 and r.json()["error"]["code"] == "max_per_operation"
    assert staff.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1}).status_code == 200
    r = staff.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1})  # accidental double scan
    assert r.status_code == 422 and r.json()["error"]["code"] == "cooldown"


def test_forged_and_foreign_qr_rejected(superadmin):
    created, owner = _setup(superadmin)
    reg = register_customer(created["business"]["slug"])
    real = card_qr(reg)
    prefix, pid, sig = real.split(".")
    forged = f"{prefix}.{pid[:-1]}{'A' if pid[-1] != 'A' else 'B'}.{sig}"
    assert owner.post("/api/v1/scan/identify", {"payload": forged}).json()["error"]["code"] == "invalid_qr"
    assert owner.post("/api/v1/scan/identify", {"payload": "F1.xxx.yyy-zzzzzzz"}).status_code == 404
    # rotating the QR invalidates the old one
    cid = owner.post("/api/v1/scan/identify", {"payload": real}).json()["card_id"]
    assert owner.post(f"/api/v1/cards/{cid}/rotate-qr").status_code == 200
    assert owner.post("/api/v1/scan/identify", {"payload": real}).json()["error"]["code"] == "qr_revoked"


def test_corrections_are_auditable(superadmin):
    created, owner = _setup(superadmin)
    reg = register_customer(created["business"]["slug"])
    cid = owner.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()["card_id"]
    tx = owner.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 2}).json()["transactions"][0]
    assert owner.post(f"/api/v1/transactions/{tx['id']}/correct", {"reason": "x"}).status_code == 422
    r = owner.post(f"/api/v1/transactions/{tx['id']}/correct", {"reason": "Sello duplicado por error"})
    assert r.status_code == 200
    corr = r.json()["transactions"][0]
    assert corr["type"] == "stamp_removed" and corr["stamps_delta"] == -2 and corr["reverses_id"] == tx["id"]
    assert r.json()["card"]["stamps_balance"] == 1
    again = owner.post(f"/api/v1/transactions/{tx['id']}/correct", {"reason": "otra vez"})
    assert again.status_code == 409
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        assert db.scalar(select(func.count()).select_from(LoyaltyTransaction)) == 3  # welcome, add, removal


def test_concurrent_scans_never_lose_or_duplicate(superadmin):
    created, owner = _setup(superadmin, stamps=50)
    reg = register_customer(created["business"]["slug"])
    cid = owner.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()["card_id"]
    keys = [str(uuid.uuid4()) for _ in range(12)]
    keys += keys[:4]  # 4 retries of the same scans arrive concurrently
    results = []

    def worker(k):
        a = Api()
        a.c.cookies = owner.c.cookies
        a.csrf = owner.csrf
        results.append(a.post(f"/api/v1/cards/{cid}/stamps", {"quantity": 1}, headers={"Idempotency-Key": k}).status_code)

    threads = [threading.Thread(target=worker, args=(k,)) for k in keys]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(code in (200, 409) for code in results), results
    final = owner.get(f"/api/v1/cards/{cid}").json()
    assert final["stamps_balance"] == 1 + 12  # welcome + 12 unique scans


def test_points_program_and_catalogue_redemption(superadmin):
    from tests.conftest import business_payload

    payload = business_payload(name="[TEST] Gimnasio Fit")
    payload["program"] = {"name": "Fit Points", "type": "spend", "points_per_currency_unit": 1,
                          "accumulation_rules": {"cooldown_minutes": 0},
                          "rewards": [{"name": "Batido gratis", "cost": 50}]}
    created = superadmin.post("/api/v1/platform/businesses", payload).json()
    owner = owner_client(created)
    staff = staff_client(owner)
    reg = register_customer(created["business"]["slug"])
    cid = staff.post("/api/v1/scan/identify", {"payload": card_qr(reg)}).json()["card_id"]
    # staff cannot invent free-form points
    assert staff.post(f"/api/v1/cards/{cid}/points", {"points": 999}).status_code == 403
    r = staff.post(f"/api/v1/cards/{cid}/points", {"amount_cents": 3550})
    assert r.json()["card"]["points_balance"] == 35
    reward_id = created["program"]["rewards"][0]["id"]
    r = staff.post(f"/api/v1/cards/{cid}/redeem", {"reward_id": reward_id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "insufficient_balance"
    staff.post(f"/api/v1/cards/{cid}/points", {"amount_cents": 2000})
    r = staff.post(f"/api/v1/cards/{cid}/redeem", {"reward_id": reward_id})
    assert r.status_code == 200 and r.json()["card"]["points_balance"] == 5


def test_plan_customer_limit(superadmin):
    created, _ = _setup(superadmin)
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        plan = db.scalar(select(Plan).where(Plan.code == "premium"))
        plan.limits = {**plan.limits, "max_customers": 1}
        db.commit()
    register_customer(created["business"]["slug"])
    r = Api().post(f"/api/v1/public/b/{created['business']['slug']}/register",
                   {"name": "Otro", "email": "otro@cliente.example.com", "accept_terms": True})
    assert r.status_code == 402 and r.json()["error"]["code"] == "plan_limit"


def test_gdpr_export_and_erasure(superadmin):
    created, owner = _setup(superadmin)
    reg = register_customer(created["business"]["slug"], email="borrar@cliente.example.com")
    customer_id = owner.get("/api/v1/customers").json()["items"][0]["id"]
    data = owner.get(f"/api/v1/customers/{customer_id}/export").json()
    assert data["customer"]["email"] == "borrar@cliente.example.com" and data["consents"]
    assert owner.post(f"/api/v1/customers/{customer_id}/erase", {"reason": "Solicitud del cliente", "confirm": True}).status_code == 200
    detail = owner.get(f"/api/v1/customers/{customer_id}").json()["customer"]
    assert detail["email"] is None and detail["status"] == "erased"
    # the same person can register again later as a new customer; old card is closed
    assert Api().get(f"/api/v1/public/cards/{reg['serial']}", params={"k": reg["access_key"]}).json()["status"] == "closed"


def test_csv_export_escapes_formulas(superadmin):
    created, owner = _setup(superadmin)
    register_customer(created["business"]["slug"], name="=HYPERLINK(\"x\")")
    csv_text = owner.get("/api/v1/customers/export/csv").text
    assert "'=HYPERLINK" in csv_text
