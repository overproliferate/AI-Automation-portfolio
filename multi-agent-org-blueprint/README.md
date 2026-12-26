# Multi-agent org blueprint: routing, brand isolation, and approval gates

A small governance layer for a fleet of specialist agents. An executive router assigns work, specialists stay inside one brand, and consequential actions stop at a human approval gate.

The example org is fictional: Acme Studio and Northstar Ops, with mail and DNS on `.example` domains.

Designed and directed by Justin Lujan, built with AI coding agents.

## Architecture

```mermaid
flowchart TD
    Human[Human operator] -->|approves consequential actions| Gate[Approval gate]
    Inbox[Incoming task] --> Exec[Executive router]
    Exec -->|capability + brand| AcmeResearch[Acme research specialist]
    Exec -->|capability + brand| AcmeOutreach[Acme outreach specialist]
    Exec -->|capability + brand| NorthstarOps[Northstar ops specialist]
    Exec -->|spend review| Finance[Spend reviewer]
    AcmeResearch -->|same brand only| AcmeOutreach
    AcmeOutreach -->|draft by default| Gate
    NorthstarOps -->|DNS or account change| Gate
    Finance -->|spend| Gate
    Gate -->|approved| Execute[Execute action]
    Gate -->|rejected or missing| Hold[Hold and escalate]
    AcmeOutreach -.->|blocked| NorthstarOps
    NorthstarOps -.->|blocked| AcmeResearch
```

Brand isolation is a hard rule: a specialist scoped to Acme Studio cannot read, draft, or send as Northstar Ops. Cross-brand mentions in a task payload are treated as leaks and rejected.

## What the policy engine does

`policy_engine.py` is standard-library Python with three jobs:

1. **Role-card validator.** Every role needs `id`, `title`, `brand`, `kind`, and `capabilities`. Specialists cannot use brand `*`. Each brand needs at least one specialist. The policy must list the consequential actions.
2. **Task-handoff router.** A task names a brand and a capability. The router picks a matching specialist on that brand, or escalates to the executive if none exists.
3. **Action-policy checker.** Spending, external email/messaging, and account/DNS changes return `needs_approval` unless the request includes `human_approved` and an `approval_id`.

## Run

```bash
cd multi-agent-org-blueprint
python3 policy_engine.py validate examples/org_blueprint.json
python3 policy_engine.py route examples/org_blueprint.json --brand acme-studio --capability qualify_lead
python3 policy_engine.py check examples/org_blueprint.json --role outreach-acme --action send_external_email --brand acme-studio
python3 policy_engine.py check examples/org_blueprint.json --role outreach-acme --action send_external_email --brand acme-studio --human-approved --approval-id EX-1001
```

The third command exits non-zero with `"decision": "needs_approval"`. The fourth command is the approved path.

## Tests

From the repo root:

```bash
pytest tests/test_policy_engine.py
```

Coverage includes valid and invalid role cards, brand-leak rejection, and approval-gate enforcement.

## Honest notes

This folder is a sanitized blueprint and checker. It does not connect to live mail, DNS, or billing systems. Real org charts, customer brands, and approval logs stay private.
