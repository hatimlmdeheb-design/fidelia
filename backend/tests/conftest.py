"""Test setup: real PostgreSQL (with RLS) + real Redis. Test data is clearly labelled "[TEST]"."""

import os

os.environ.setdefault("ENV", "test")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://fidelia:fidelia_dev@localhost:5432/fidelia_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("UPLOAD_DIR", "/tmp/fidelia-test-uploads")
os.environ.setdefault("PUBLIC_BASE_URL", "https://app.test")
os.environ.setdefault("API_BASE_URL", "https://api.test")
# no real providers in tests unless a test configures them explicitly
for k in ("SMTP_HOST", "TWILIO_ACCOUNT_SID", "WHATSAPP_TOKEN", "STRIPE_SECRET_KEY", "APPLE_PASS_TYPE_ID",
          "GOOGLE_WALLET_ISSUER_ID", "AI_API_KEY"):
    os.environ.pop(k, None)

import uuid  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal, engine, set_rls  # noqa: E402
from app.core.ratelimit import get_redis  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.services.seed import ensure_superadmin, seed_reference_data  # noqa: E402

PASSWORD = "Prueba-Segura-2026"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    assert "fidelia_test" in settings.DATABASE_URL, "refusing to run tests against a non-test database"
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def _clean():
    with engine.begin() as c:
        tables = c.execute(text("select tablename from pg_tables where schemaname='public' "
                                "and tablename not in ('alembic_version','permissions')")).scalars().all()
        c.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))
    get_redis().flushdb()
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        seed_reference_data(db)
        ensure_superadmin(db, "admin@plataforma.example.com", "[TEST] Superadmin", hash_password(PASSWORD))
        db.commit()
    from app.services.messaging import providers
    providers._registry.clear()
    yield


class Api:
    """TestClient wrapper that sends the CSRF header automatically."""

    def __init__(self):
        self.c = TestClient(app, base_url="https://api.test")
        self.csrf = None
        self.headers: dict[str, str] = {}

    def _h(self, extra=None):
        h = dict(self.headers)
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        h.update(extra or {})
        return h

    def get(self, url, **kw):
        return self.c.get(url, headers=self._h(kw.pop("headers", None)), **kw)

    def post(self, url, json=None, **kw):
        return self.c.post(url, json=json, headers=self._h(kw.pop("headers", None)), **kw)

    def patch(self, url, json=None, **kw):
        return self.c.patch(url, json=json, headers=self._h(kw.pop("headers", None)), **kw)

    def put(self, url, json=None, **kw):
        return self.c.put(url, json=json, headers=self._h(kw.pop("headers", None)), **kw)

    def delete(self, url, **kw):
        return self.c.delete(url, headers=self._h(kw.pop("headers", None)), **kw)

    def login(self, email, password=PASSWORD):
        r = self.post("/api/v1/auth/login", {"email": email, "password": password})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        return r.json()


@pytest.fixture
def superadmin() -> Api:
    a = Api()
    a.login("admin@plataforma.example.com")
    return a


def business_payload(name="[TEST] Cafetería Aroma", admin_email=None, stamps=8, **over):
    data = {
        "name": name, "sector": "cafeteria", "city": "Madrid", "country": "ES", "email": "hola@aroma.example.com",
        "primary_color": "#3B2416", "secondary_color": "#D9A066",
        "admin_name": "[TEST] Laura Dueña", "admin_email": admin_email or f"owner-{uuid.uuid4().hex[:6]}@negocio.example.com",
        "plan_code": "premium",
        "program": {"name": "Club Aroma", "type": "stamps", "stamps_required": stamps,
                    "reward_description": "Café gratis", "welcome_stamps": 1,
                    "accumulation_rules": {"cooldown_minutes": 0, "max_per_operation": 5}},
        "registration_fields": {"name": "required", "email": "optional", "phone": "optional", "birthdate": "optional"},
    }
    data.update(over)
    return data


def create_business(superadmin: Api, **kw) -> dict:
    r = superadmin.post("/api/v1/platform/businesses", business_payload(**kw))
    assert r.status_code == 201, r.text
    return r.json()


def owner_client(created: dict) -> Api:
    """Accept the owner's invitation (sets password) and return a logged-in client."""
    token = created["admin_invite_url"].split("token=")[1]
    a = Api()
    r = a.post("/api/v1/auth/invite/accept", {"token": token, "password": PASSWORD})
    assert r.status_code == 200, r.text
    a.csrf = r.json()["csrf_token"]
    return a


def staff_client(owner: Api, email=None) -> Api:
    roles = owner.get("/api/v1/business/roles").json()
    staff_role = next(r for r in roles if r["code"] == "staff")
    r = owner.post("/api/v1/business/employees", {"full_name": "[TEST] Pedro Camarero",
                                                  "email": email or f"staff-{uuid.uuid4().hex[:6]}@negocio.example.com",
                                                  "role_id": staff_role["id"]})
    assert r.status_code == 201, r.text
    token = r.json()["invite_url"].split("token=")[1]
    a = Api()
    r = a.post("/api/v1/auth/invite/accept", {"token": token, "password": PASSWORD})
    assert r.status_code == 200, r.text
    a.csrf = r.json()["csrf_token"]
    return a


def register_customer(slug: str, **over) -> dict:
    a = Api()
    data = {"name": "[TEST] María Cliente", "email": f"maria-{uuid.uuid4().hex[:6]}@cliente.example.com",
            "phone": None, "accept_terms": True, "consent_email": True}
    data.update(over)
    r = a.post(f"/api/v1/public/b/{slug}/register", data)
    assert r.status_code == 201, r.text
    return r.json()


def card_qr(reg: dict) -> str:
    r = Api().get(f"/api/v1/public/cards/{reg['serial']}", params={"k": reg["access_key"]})
    assert r.status_code == 200, r.text
    return r.json()["qr_payload"]
