#!/usr/bin/env python3
"""Role-card validator, task-handoff router, and action-policy checker.

Enforces brand isolation and human approval gates for consequential actions:
spending, external email/messaging, and account or DNS changes.

Standard library only. Example data is fictional.

Usage:
  python3 policy_engine.py validate examples/org_blueprint.json
  python3 policy_engine.py route examples/org_blueprint.json --brand acme-studio --capability qualify_lead
  python3 policy_engine.py check examples/org_blueprint.json --role outreach-acme --action send_external_email --brand acme-studio
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REQUIRED_ROLE_FIELDS = ("id", "title", "brand", "kind", "capabilities")
VALID_KINDS = {"executive", "specialist", "reviewer"}
CONSEQUENTIAL_ACTIONS = {
    "spend",
    "purchase",
    "send_external_email",
    "send_external_message",
    "dns_change",
    "account_change",
}


def load_blueprint(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _index_roles(blueprint: dict) -> dict[str, dict]:
    return {role["id"]: role for role in blueprint.get("roles", []) if "id" in role}


def _brand_ids(blueprint: dict) -> set[str]:
    return {brand["id"] for brand in blueprint.get("brands", []) if "id" in brand}


def validate_role_card(role: dict, blueprint: dict) -> list[str]:
    errors = []
    for field in REQUIRED_ROLE_FIELDS:
        if not role.get(field):
            errors.append(f"role card missing {field}")
    kind = role.get("kind")
    if kind and kind not in VALID_KINDS:
        errors.append(f"role {role.get('id', '?')} has unknown kind {kind}")
    brand = role.get("brand")
    brands = _brand_ids(blueprint)
    if brand and brand not in brands and brand != "*":
        errors.append(f"role {role.get('id', '?')} references unknown brand {brand}")
    if kind == "executive" and brand not in {None, "*"} and brand not in brands:
        errors.append(f"executive {role.get('id', '?')} must use brand '*' or a known brand")
    if kind == "specialist" and brand == "*":
        errors.append(f"specialist {role.get('id', '?')} cannot use brand '*'; specialists are brand-scoped")
    caps = role.get("capabilities")
    if caps is not None and (not isinstance(caps, list) or not all(isinstance(c, str) and c for c in caps)):
        errors.append(f"role {role.get('id', '?')} capabilities must be a list of non-empty strings")
    reports_to = role.get("reports_to")
    if reports_to:
        ids = {r.get("id") for r in blueprint.get("roles", [])}
        if reports_to not in ids:
            errors.append(f"role {role.get('id', '?')} reports_to unknown role {reports_to}")
    return errors


def validate_blueprint(blueprint: dict) -> list[str]:
    errors = []
    if not blueprint.get("brands"):
        errors.append("blueprint has no brands")
    if not blueprint.get("roles"):
        errors.append("blueprint has no roles")
    seen = set()
    for role in blueprint.get("roles", []):
        role_id = role.get("id")
        if role_id in seen:
            errors.append(f"duplicate role id {role_id}")
        if role_id:
            seen.add(role_id)
        errors.extend(validate_role_card(role, blueprint))
    executives = [r for r in blueprint.get("roles", []) if r.get("kind") == "executive"]
    if not executives:
        errors.append("blueprint needs at least one executive role")
    brands = _brand_ids(blueprint)
    for brand in brands:
        specialists = [
            r for r in blueprint.get("roles", []) if r.get("kind") == "specialist" and r.get("brand") == brand
        ]
        if not specialists:
            errors.append(f"brand {brand} has no specialist roles")
    policy = blueprint.get("policy") or {}
    gated = set(policy.get("approval_required_for") or [])
    missing = CONSEQUENTIAL_ACTIONS - gated
    if missing:
        errors.append("policy must gate consequential actions: " + ", ".join(sorted(missing)))
    return errors


def detect_brand_leak(payload: dict, actor_brand: str, blueprint: dict) -> list[str]:
    """Reject work that names another brand's identifiers, domains, or mailboxes."""
    leaks = []
    if actor_brand == "*":
        return leaks
    haystacks = []
    for key in ("brand", "target_brand", "from_brand", "mailbox", "domain", "notes", "body", "subject"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            haystacks.append(value.lower())
    mentioned = payload.get("mentioned_brands") or []
    if isinstance(mentioned, list):
        haystacks.extend(str(item).lower() for item in mentioned)

    for brand in blueprint.get("brands", []):
        brand_id = brand["id"]
        if brand_id == actor_brand:
            continue
        tokens = {brand_id.lower(), str(brand.get("name", "")).lower(), str(brand.get("domain", "")).lower()}
        tokens.update(str(alias).lower() for alias in brand.get("aliases") or [])
        tokens.discard("")
        for text in haystacks:
            if text == brand_id.lower() or any(token and token in text for token in tokens):
                leaks.append(f"brand leak: {actor_brand} payload references {brand_id}")
                break
    target = payload.get("brand") or payload.get("target_brand")
    if target and actor_brand != "*" and target != actor_brand:
        leaks.append(f"brand leak: actor brand {actor_brand} cannot act on {target}")
    return list(dict.fromkeys(leaks))


def route_task(blueprint: dict, task: dict) -> dict:
    errors = validate_blueprint(blueprint)
    if errors:
        return {"ok": False, "errors": errors, "assignee": None}

    brand = task.get("brand")
    capability = task.get("capability")
    if not brand or not capability:
        return {"ok": False, "errors": ["task requires brand and capability"], "assignee": None}
    if brand not in _brand_ids(blueprint):
        return {"ok": False, "errors": [f"unknown brand {brand}"], "assignee": None}

    leaks = detect_brand_leak(task, brand, blueprint)
    if leaks:
        return {"ok": False, "errors": leaks, "assignee": None}

    candidates = [
        role
        for role in blueprint.get("roles", [])
        if role.get("kind") == "specialist" and role.get("brand") == brand and capability in (role.get("capabilities") or [])
    ]
    if not candidates:
        executive = next((role for role in blueprint.get("roles", []) if role.get("kind") == "executive"), None)
        return {
            "ok": False,
            "errors": [f"no specialist on brand {brand} has capability {capability}"],
            "assignee": None,
            "escalate_to": executive["id"] if executive else None,
        }
    assignee = sorted(candidates, key=lambda role: role["id"])[0]
    return {
        "ok": True,
        "errors": [],
        "assignee": assignee["id"],
        "brand": brand,
        "capability": capability,
        "reports_to": assignee.get("reports_to"),
    }


def check_action(blueprint: dict, request: dict) -> dict:
    """Decide whether a role may take an action. Consequential actions need human approval."""
    errors = validate_blueprint(blueprint)
    if errors:
        return {"ok": False, "decision": "reject", "errors": errors}

    roles = _index_roles(blueprint)
    role_id = request.get("role")
    action = request.get("action")
    brand = request.get("brand")
    role = roles.get(role_id)
    if not role:
        return {"ok": False, "decision": "reject", "errors": [f"unknown role {role_id}"]}
    if not action:
        return {"ok": False, "decision": "reject", "errors": ["action is required"]}

    actor_brand = role.get("brand")
    leaks = detect_brand_leak({**request, "brand": brand or actor_brand}, actor_brand if actor_brand != "*" else (brand or "*"), blueprint)
    if actor_brand not in {"*", None} and brand and brand != actor_brand:
        leaks.append(f"brand leak: role {role_id} is scoped to {actor_brand}, not {brand}")
    if leaks:
        return {"ok": False, "decision": "reject", "errors": list(dict.fromkeys(leaks))}

    allowed = set(role.get("allowed_actions") or role.get("capabilities") or [])
    if action not in allowed and role.get("kind") != "executive":
        return {"ok": False, "decision": "reject", "errors": [f"role {role_id} is not allowed to {action}"]}

    policy = blueprint.get("policy") or {}
    gated = set(policy.get("approval_required_for") or CONSEQUENTIAL_ACTIONS)
    needs_approval = action in gated or action in CONSEQUENTIAL_ACTIONS
    approved = bool(request.get("human_approved"))
    approval_id = request.get("approval_id")

    if needs_approval and not (approved and approval_id):
        return {
            "ok": False,
            "decision": "needs_approval",
            "errors": [f"{action} requires a human approval gate"],
            "approval_gate": action,
            "role": role_id,
            "brand": brand or actor_brand,
        }

    return {
        "ok": True,
        "decision": "allow",
        "errors": [],
        "role": role_id,
        "action": action,
        "brand": brand or actor_brand,
        "approval_id": approval_id if needs_approval else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-agent org policy engine")
    parser.add_argument("command", choices=["validate", "route", "check"])
    parser.add_argument("blueprint", nargs="?", default=str(HERE / "examples" / "org_blueprint.json"))
    parser.add_argument("--brand")
    parser.add_argument("--capability")
    parser.add_argument("--role")
    parser.add_argument("--action")
    parser.add_argument("--human-approved", action="store_true")
    parser.add_argument("--approval-id")
    args = parser.parse_args(argv)

    blueprint = load_blueprint(args.blueprint)
    if args.command == "validate":
        errors = validate_blueprint(blueprint)
        print(json.dumps({"ok": not errors, "errors": errors}, indent=2))
        return 0 if not errors else 1
    if args.command == "route":
        result = route_task(blueprint, {"brand": args.brand, "capability": args.capability})
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    result = check_action(
        blueprint,
        {
            "role": args.role,
            "action": args.action,
            "brand": args.brand,
            "human_approved": args.human_approved,
            "approval_id": args.approval_id,
        },
    )
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
