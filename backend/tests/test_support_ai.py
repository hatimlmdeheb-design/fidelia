"""Support tickets (isolation, internal notes) and the AI program assistant (proposal → apply, never balances)."""

import pytest

from app.core.config import settings
from app.services import ai
from tests.conftest import Api, create_business, owner_client, register_customer, staff_client


# ---------------------------------------------------------------- support
def test_ticket_flow_and_internal_notes(superadmin: Api):
    a = owner_client(create_business(superadmin, name="[TEST] Negocio A"))
    b = owner_client(create_business(superadmin, name="[TEST] Negocio B"))

    r = a.post("/api/v1/support/tickets", {"subject": "No veo mi QR", "category": "technical", "body": "Ayuda por favor"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]

    # the other business can neither list nor read it
    assert b.get("/api/v1/support/tickets").json() == []
    assert b.get(f"/api/v1/support/tickets/{tid}").status_code == 404
    assert b.post(f"/api/v1/support/tickets/{tid}/reply", {"body": "hola"}).status_code == 404

    # platform answers publicly and adds an internal note
    assert superadmin.post(f"/api/v1/platform/support/tickets/{tid}/reply", {"body": "Revisado", "internal": False}).status_code == 201
    assert superadmin.post(f"/api/v1/platform/support/tickets/{tid}/reply", {"body": "Nota interna: cliente VIP", "internal": True}).status_code == 201

    thread = a.get(f"/api/v1/support/tickets/{tid}").json()["thread"]
    assert [m["body"] for m in thread] == ["Ayuda por favor", "Revisado"]  # internal note hidden
    full = superadmin.get(f"/api/v1/platform/support/tickets/{tid}").json()["thread"]
    assert len(full) == 3 and full[-1]["is_internal"]

    assert superadmin.patch(f"/api/v1/platform/support/tickets/{tid}", {"status": "closed", "priority": "urgent"}).status_code == 200
    assert a.post(f"/api/v1/support/tickets/{tid}/reply", {"body": "otra cosa"}).status_code == 409


def test_business_cannot_set_urgent_priority(superadmin: Api):
    a = owner_client(create_business(superadmin))
    r = a.post("/api/v1/support/tickets", {"subject": "Urgente", "priority": "urgent", "body": "x" * 10})
    assert r.status_code == 422


# ---------------------------------------------------------------- AI assistant
PROPOSAL = {
    "program_name": "Club Aroma", "program_type": "stamps", "stamps_required": 9, "points_per_visit": None,
    "points_per_euro": None, "spend_goal_euros": None, "welcome_stamps": 1, "reward_description": "Un café gratis",
    "reward_expiry_days": 60, "cooldown_minutes": 30, "terms": "Un sello por consumición.",
    "welcome_message": "¡Bienvenido a {negocio}!", "colors": {"primary": "#0d1b2b", "secondary": "#833A57", "text": "#FFFFFF"},
    "rewards": [{"name": "Tarta de cumpleaños", "cost": 1, "kind": "birthday"}],
    "campaigns": [{"name": "Vuelve", "channel": "email", "template_key": "winback", "subject": "Te echamos de menos",
                   "body": "Hola {nombre}", "audience": "inactive_30"}],
    "automations": [{"name": "Bienvenida IA", "trigger": "customer_registered", "days": None, "template_key": "welcome"}],
    "segments": ["Clientes de mañana"], "rationale": "Ticket bajo y visitas frecuentes.",
}


class FakeProvider(ai.AIProvider):
    """Test double for the external model: returns a fixed, schema-valid proposal."""
    name = "fake"
    calls = 0

    def is_configured(self):
        return True

    def propose_program(self, brief):
        FakeProvider.calls += 1
        return ai.AIResult(proposal=ai.Proposal.model_validate(PROPOSAL), provider="fake", model="fake-model",
                           input_tokens=1200, output_tokens=800)


@pytest.fixture
def fake_ai(monkeypatch):
    FakeProvider.calls = 0
    monkeypatch.setattr(ai, "get_provider", lambda: FakeProvider())


def test_ai_not_configured_is_reported(superadmin: Api, monkeypatch):
    monkeypatch.setattr(settings, "AI_API_KEY", None)
    a = owner_client(create_business(superadmin))
    r = a.post("/api/v1/business/ai/program-suggestion", {"name": "[TEST] Aroma"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "ai_not_configured"


def test_ai_proposal_apply_never_touches_balances(superadmin: Api, fake_ai):
    created = create_business(superadmin, stamps=8)
    owner = owner_client(created)
    reg = register_customer(created["business"]["slug"])
    # register a price so the cost is computed from real usage × configured price
    assert superadmin.post("/api/v1/platform/costs/prices", {"provider": "anthropic", "metric": "ai_input_1k", "unit_cost_micros": 4000}).status_code == 201
    assert superadmin.post("/api/v1/platform/costs/prices", {"provider": "anthropic", "metric": "ai_output_1k", "unit_cost_micros": 20000}).status_code == 201

    r = owner.post("/api/v1/business/ai/program-suggestion", {"name": "[TEST] Cafetería Aroma", "sector": "Cafetería"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["usage"]["cost_micros"] == round(1.2 * 4000 + 0.8 * 20000)

    before = owner.get("/api/v1/customers").json()["items"][0]
    r = owner.post(f"/api/v1/business/ai/suggestions/{sid}/apply", {"campaigns": True, "automations": True})
    assert r.status_code == 200, r.text
    assert set(r.json()["applied"]) == {"program", "rewards", "colors", "campaigns", "automations"}

    prog = owner.get("/api/v1/business/programs").json()[0]
    assert prog["name"] == "Club Aroma" and prog["stamps_required"] == 9
    assert owner.get("/api/v1/business").json()["primary_color"] == "#0D1B2B"
    camp = owner.get("/api/v1/campaigns").json()["items"]
    assert camp and all(c["status"] == "draft" for c in camp)  # nothing is sent
    rules = owner.get("/api/v1/automations").json()["items"]
    assert any(x["name"] == "Bienvenida IA" and not x["is_active"] for x in rules)

    after = owner.get("/api/v1/customers").json()["items"][0]
    assert (after["stamps"], after["points"]) == (before["stamps"], before["points"])
    assert reg  # customer existed before applying

    # cannot apply twice
    assert owner.post(f"/api/v1/business/ai/suggestions/{sid}/apply", {}).status_code == 409


def test_ai_plan_quota_and_permissions(superadmin: Api, fake_ai):
    created = create_business(superadmin, plan_code="starter")  # 3 AI requests / month
    owner = owner_client(created)
    staff = staff_client(owner)
    assert staff.post("/api/v1/business/ai/program-suggestion", {"name": "[TEST] x"}).status_code == 403
    for _ in range(3):
        assert owner.post("/api/v1/business/ai/program-suggestion", {"name": "[TEST] x"}).status_code == 201
    r = owner.post("/api/v1/business/ai/program-suggestion", {"name": "[TEST] x"})
    assert r.status_code == 402
    assert FakeProvider.calls == 3


def test_ai_edited_proposal_is_validated(superadmin: Api, fake_ai):
    owner = owner_client(create_business(superadmin))
    sid = owner.post("/api/v1/business/ai/program-suggestion", {"name": "[TEST] x"}).json()["id"]
    bad = {**PROPOSAL, "stamps_required": 3, "welcome_stamps": 5}  # welcome >= required is invalid
    r = owner.post(f"/api/v1/business/ai/suggestions/{sid}/apply", {"proposal": bad})
    assert r.status_code == 422
    ok = {**PROPOSAL, "program_name": "Editado por el dueño"}
    r = owner.post(f"/api/v1/business/ai/suggestions/{sid}/apply", {"proposal": ok, "rewards": False})
    assert r.status_code == 200 and r.json()["status"] == "edited"
