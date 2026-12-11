# Second Brain: a queryable decision system with an MCP server

A small Python service that stores one person's **rules, past decisions, taste verdicts and current priorities** in SQLite and lets AI agents
query it *before* they act. An agent calls `decide_check("buy a new subscription")` and gets back the matching rules, similar past decisions,
and a flag: `proceed`, `proceed_if_compliant` or `ask_owner`.

> **This repo ships the code and a fictional example dataset only** (`app/seed_example.py`, every row marked `EXAMPLE DATA`).
> The real rules, decisions and preferences this was built around are private and are not included.

![Second Brain dashboard with the example seed data](../docs/media/second-brain-dashboard.png)

## Stack
Python, FastAPI + uvicorn (REST API and a small dashboard), SQLite with **FTS5 full-text search** (porter stemming, BM25 ranking),
the official `mcp` Python SDK (FastMCP, stdio transport), plain HTML/JS dashboard.

## How it works (architecture note)
- `app/brain.py`: schema (rules, decisions, taste_examples, live_priorities, inbox), an FTS5 index kept in sync on every write,
  `search()` (BM25 with domain filtering and aliases) and `decide_check()`.
- `decide_check()` searches the index, gates matches by an absolute score floor plus a share of the best hit per module (drops one-word noise),
  then decides the flag: any matched rule marked `requires_approval` -> `ask_owner`; no rule matched -> `ask_owner` with low confidence;
  strongly matched red lines -> `proceed_if_compliant`; otherwise `proceed`.
- `app/api.py`: FastAPI REST API with a localhost-only middleware (also blocks DNS rebinding via Host check) and a constant-time token check.
  The token is generated on first start into `data/api_token` (git-ignored).
- `app/mcp_server.py`: MCP server exposing `decide_check`, `search_brain`, `get_rules`, `get_live_priorities`, `list_decisions`,
  `get_taste`, `log_decision`, `log_taste_verdict` and `capture_note`. It reads and writes the SQLite file directly, so it works even if the REST API is down.
- `app/dashboard.html`: single-file dashboard (check, rules, decision log, taste, priorities, inbox).

## Run
```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/python scripts/smoke_test.py          # offline test against the example data
bash scripts/start.sh                          # API + dashboard on http://127.0.0.1:8815 (seeds example data on first run)
venv/bin/python app/mcp_server.py              # MCP server over stdio (point your MCP client at this command)
```
Environment (all optional): `BRAIN_DB`, `BRAIN_TOKEN_FILE`, `BRAIN_PORT`. See the top-level `.env.example`.

## Status
Working personal tooling, not a hosted product. Single user, local only by design.
