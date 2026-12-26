"""Policy engine: role cards, brand isolation, and approval gates. Fictional fixtures only."""
import copy
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = ROOT / "multi-agent-org-blueprint" / "policy_engine.py"
BLUEPRINT_PATH = ROOT / "multi-agent-org-blueprint" / "examples" / "org_blueprint.json"

_spec = importlib.util.spec_from_file_location("portfolio_policy_engine", ENGINE_PATH)
engine = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(engine)


def _blueprint():
    return json.loads(BLUEPRINT_PATH.read_text(encoding="utf-8"))


def test_example_blueprint_validates():
    errors = engine.validate_blueprint(_blueprint())
    assert errors == []


def test_invalid_role_card_missing_fields():
    blueprint = _blueprint()
    errors = engine.validate_role_card({"id": "broken"}, blueprint)
    assert any("missing title" in err for err in errors)
    assert any("missing brand" in err for err in errors)


def test_specialist_cannot_use_wildcard_brand():
    blueprint = _blueprint()
    role = {
        "id": "rogue",
        "title": "Rogue specialist",
        "brand": "*",
        "kind": "specialist",
        "capabilities": ["qualify_lead"],
        "reports_to": "exec-router",
    }
    errors = engine.validate_role_card(role, blueprint)
    assert any("brand-scoped" in err for err in errors)


def test_duplicate_role_id_is_rejected():
    blueprint = _blueprint()
    blueprint["roles"].append(copy.deepcopy(blueprint["roles"][1]))
    errors = engine.validate_blueprint(blueprint)
    assert any("duplicate role id" in err for err in errors)


def test_policy_must_gate_consequential_actions():
    blueprint = _blueprint()
    blueprint["policy"]["approval_required_for"] = ["spend"]
    errors = engine.validate_blueprint(blueprint)
    assert any("consequential actions" in err for err in errors)


def test_route_picks_same_brand_specialist():
    result = engine.route_task(_blueprint(), {"brand": "acme-studio", "capability": "qualify_lead"})
    assert result["ok"] is True
    assert result["assignee"] == "research-acme"
    assert result["brand"] == "acme-studio"


def test_route_does_not_cross_brands():
    result = engine.route_task(_blueprint(), {"brand": "northstar-ops", "capability": "draft_outreach"})
    assert result["ok"] is False
    assert result["assignee"] is None
    assert result["escalate_to"] == "exec-router"


def test_route_rejects_brand_leak_in_task():
    result = engine.route_task(
        _blueprint(),
        {
            "brand": "acme-studio",
            "capability": "qualify_lead",
            "notes": "also copy the northstar-ops.example playbook",
        },
    )
    assert result["ok"] is False
    assert any("brand leak" in err for err in result["errors"])


def test_send_email_requires_approval_gate():
    result = engine.check_action(
        _blueprint(),
        {"role": "outreach-acme", "action": "send_external_email", "brand": "acme-studio"},
    )
    assert result["ok"] is False
    assert result["decision"] == "needs_approval"


def test_send_email_allowed_after_human_approval():
    result = engine.check_action(
        _blueprint(),
        {
            "role": "outreach-acme",
            "action": "send_external_email",
            "brand": "acme-studio",
            "human_approved": True,
            "approval_id": "EX-1001",
        },
    )
    assert result["ok"] is True
    assert result["decision"] == "allow"
    assert result["approval_id"] == "EX-1001"


def test_dns_change_requires_approval():
    result = engine.check_action(
        _blueprint(),
        {"role": "ops-northstar", "action": "dns_change", "brand": "northstar-ops"},
    )
    assert result["decision"] == "needs_approval"


def test_spend_requires_approval():
    result = engine.check_action(
        _blueprint(),
        {"role": "finance-reviewer", "action": "spend", "brand": "acme-studio"},
    )
    assert result["decision"] == "needs_approval"


def test_action_rejects_cross_brand_role():
    result = engine.check_action(
        _blueprint(),
        {"role": "outreach-acme", "action": "draft_outreach", "brand": "northstar-ops"},
    )
    assert result["ok"] is False
    assert result["decision"] == "reject"
    assert any("brand leak" in err or "scoped to" in err for err in result["errors"])


def test_draft_outreach_does_not_need_approval():
    result = engine.check_action(
        _blueprint(),
        {"role": "outreach-acme", "action": "draft_outreach", "brand": "acme-studio"},
    )
    assert result["ok"] is True
    assert result["decision"] == "allow"
