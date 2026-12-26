# Lead outreach pipeline: qualify, isolate brands, draft first

A config-driven B2B prospecting workflow. It scores synthetic prospects, remembers who was already processed, keeps each brand's mailbox and daily cap separate, and writes drafts. Auto-send stays off unless a brand's policy sets both `send_mode: auto` and `auto_send_approved: true`. Even then, this public demo only queues a dry-run record. It never sends email.

Example brands are Acme Studio (`acme-studio.example`) and Northstar Ops (`northstar-ops.example`). Prospect emails use `example.com`.

Designed and directed by Justin Lujan, built with AI coding agents.

## Workflow

1. **Ingest** prospects and brand configs from JSON.
2. **Qualify** with a transparent score (email, role, company, and named buying signals).
3. **Deduplicate** across runs in SQLite, keyed by normalized email.
4. **Isolate brands.** A prospect assigned to Acme Studio cannot mention Northstar Ops domains or mailboxes, and each brand sends only from its own domain.
5. **Rate-limit** per brand per UTC day.
6. **Draft vs auto-send.** Default is `draft`. Unapproved `auto` still produces drafts.

## Run

```bash
cd lead-outreach-pipeline
python3 pipeline.py --prospects examples/prospects.json --brands examples/brands.json --db /tmp/lead-pipeline.db
```

The command prints a JSON report: ingested, qualified, duplicates, rejected, rate-limited, drafts, and auto-send queue. `sent` is always empty in this repo.

Re-running with the same `--db` demonstrates cross-run deduplication.

## Policy defaults

| Setting | Default | Effect |
|---|---|---|
| `send_mode` | `draft` | Pipeline writes a draft and stops. |
| `auto_send_approved` | `false` | Even `send_mode: auto` stays in draft until a human sets this true. |
| `daily_limit` | per brand | Extra qualified prospects that day are marked rate-limited, not drafted. |

Northstar Ops in the example file has `send_mode: auto` and `auto_send_approved: false` on purpose, so the safer path is visible.

## Tests

From the repo root:

```bash
pytest tests/test_lead_pipeline.py
```

Tests use temporary SQLite files and the synthetic example fixtures.

## Honest notes

No real prospect lists, customer brands, or mail credentials are included. Connecting this pattern to a live mailbox would still need an approval gate and a secrets store outside git.
