"""Load a clearly-labelled DEMO dataset into a development install, through the public API.

Every record goes through the same endpoints and rules as real usage (registration, idempotent stamps,
redemptions). Refuses to run when ENV=production.

    python scripts/demo_seed.py http://localhost:8000 demo@fidelia.example.com 'Nombre' PASSWORD
"""

import sys
import uuid

import httpx

sys.path.insert(0, ".")
from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal, set_rls  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.services.seed import ensure_superadmin, seed_reference_data  # noqa: E402

CUSTOMERS = ["Lucía Romero", "Javier Ortega", "Marta Gil", "Sergio Navarro", "Paula Ruiz", "Andrés Molina",
             "Elena Castro", "David Herrera", "Carmen Vidal", "Raúl Domínguez", "Irene Santos", "Pablo Iglesias"]


class Client:
    def __init__(self, base: str):
        self.c = httpx.Client(base_url=base, timeout=30)
        self.csrf: str | None = None

    def call(self, method: str, path: str, json=None, headers=None):
        h = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        h.update(headers or {})
        r = self.c.request(method, path, json=json, headers=h)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {path} -> {r.status_code} {r.text}")
        return r.json() if r.content else None


def main(base: str, email: str, name: str, password: str) -> None:
    if settings.ENV == "production":
        raise SystemExit("demo_seed no se ejecuta en producción")
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        seed_reference_data(db)
        ensure_superadmin(db, email, name, hash_password(password))
        db.commit()

    admin = Client(base)
    admin.csrf = admin.call("POST", "/api/v1/auth/login", {"email": email, "password": password})["csrf_token"]

    def create(bname, sector, city, colors, program, plan):
        owner_email = f"owner-{uuid.uuid4().hex[:6]}@demo.example.com"
        r = admin.call("POST", "/api/v1/platform/businesses", {
            "name": bname, "sector": sector, "city": city, "country": "ES", "plan_code": plan,
            "primary_color": colors[0], "secondary_color": colors[1], "text_color": colors[2],
            "admin_name": "Propietario Demo", "admin_email": owner_email, "program": program,
            "registration_fields": {"name": "required", "email": "optional", "phone": "optional", "birthdate": "optional"},
        })
        owner = Client(base)
        token = r["admin_invite_url"].split("token=")[1]
        owner.csrf = owner.call("POST", "/api/v1/auth/invite/accept", {"token": token, "password": password})["csrf_token"]
        return r, owner, owner_email

    r, owner, owner_email = create(
        "Barbería Norte (demo)", "Barbería", "Madrid", ("#0D1B2B", "#833A57", "#FFFFFF"),
        {"name": "Club Norte", "type": "stamps", "stamps_required": 8, "welcome_stamps": 1,
         "reward_description": "Corte gratis", "reward_expiry_days": 90,
         "accumulation_rules": {"cooldown_minutes": 0, "max_per_operation": 5}}, "premium")
    slug = r["business"]["slug"]
    cards = []
    for i, n in enumerate(CUSTOMERS):
        reg = Client(base).call("POST", f"/api/v1/public/b/{slug}/register", {
            "name": n, "email": f"cliente{i}-{uuid.uuid4().hex[:4]}@demo.example.com", "accept_terms": True,
            "consent_email": i % 3 != 0})
        cards.append(reg)
    for i, reg in enumerate(cards):
        card = owner.call("GET", f"/api/v1/cards/search?q={reg['serial']}")[0]
        qty = [7, 3, 5, 1, 6, 2, 4, 7, 0, 3, 5, 2][i]
        while qty > 0:
            step = min(qty, 5)
            res = owner.call("POST", f"/api/v1/cards/{card['card_id']}/stamps", {"quantity": step},
                             headers={"Idempotency-Key": str(uuid.uuid4())})
            qty -= step
        if i in (0, 7):
            red = res["card"]["available_rewards"]
            if red and i == 0:
                owner.call("POST", f"/api/v1/cards/{card['card_id']}/redeem", {"redemption_id": red[0]["id"]},
                           headers={"Idempotency-Key": str(uuid.uuid4())})
    owner.call("POST", "/api/v1/support/tickets", {"subject": "¿Cómo imprimo el QR en A5?", "category": "general",
                                                   "body": "Queremos ponerlo en el mostrador."})
    create("Café Aroma (demo)", "Cafetería", "Valencia", ("#3B2416", "#D9A066", "#FFFFFF"),
           {"name": "Puntos Aroma", "type": "spend", "points_per_currency_unit": 10, "reward_description": "Café gratis",
            "rewards": [{"name": "Café gratis", "cost": 150}, {"name": "Desayuno completo", "cost": 400}]}, "business")
    print(f"ok\nsuperadmin: {email}\nnegocio demo (propietario): {owner_email}\nregistro: {r['registration_url']}\n"
          f"tarjeta ejemplo: {cards[1]['card_url'] if 'card_url' in cards[1] else cards[1]}")


if __name__ == "__main__":
    main(*sys.argv[1:5])
