# Webhook timeclock: signed clock-in/out and calendar dry-run

A small timeclock that accepts HMAC-SHA256 signed webhooks, toggles clock-in and clock-out sessions, writes state with an atomic JSON replace, and rolls up minutes for today and this week. A dry-run calendar adapter shows how closed sessions pair with recurring work blocks. It does not call a calendar API.

Designed and directed by Justin Lujan, built with AI coding agents.

## Stack

- `timeclock.py`: standard library (HMAC, JSON, atomic file replace).
- `webhook_app.py`: FastAPI, matching the other HTTP apps in this repo.

CI already installs FastAPI through `doc-qa-app/requirements.txt`.

## Security

Webhook requests must include `X-Timeclock-Signature: sha256=<hex>`, where the hex digest is HMAC-SHA256 of the raw body using `TIMECLOCK_WEBHOOK_SECRET`. Verification uses `hmac.compare_digest`. Missing or invalid signatures return 401.

The secret is read from the environment. This repo does not ship a real secret. For a local demo you can export a throwaway value such as `replace-me`.

## Run

```bash
cd webhook-timeclock
export TIMECLOCK_WEBHOOK_SECRET=replace-me
python3 timeclock.py status
python3 -m uvicorn webhook_app:app --host 127.0.0.1 --port 8830
```

Sign a toggle locally:

```bash
python3 - <<'PY'
import hashlib, hmac, json, os, urllib.request
secret = os.environ["TIMECLOCK_WEBHOOK_SECRET"].encode()
body = json.dumps({"action": "toggle"}).encode()
sig = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
req = urllib.request.Request(
    "http://127.0.0.1:8830/webhook",
    data=body,
    headers={"Content-Type": "application/json", "X-Timeclock-Signature": sig},
    method="POST",
)
print(urllib.request.urlopen(req).read().decode())
PY
```

Dry-run calendar pairing:

```bash
python3 timeclock.py calendar-sync --blocks examples/calendar_blocks.json --dry-run
```

## State

Runtime state defaults to `webhook-timeclock/data/timeclock.json` (git-ignored). Override with `TIMECLOCK_STATE`. Writes go to a temp file in the same directory, then `os.replace`.

## Tests

From the repo root:

```bash
pytest tests/test_timeclock.py
```

Coverage includes valid, invalid, and missing signatures, clock-in/out transitions, rollup math, and the dry-run calendar adapter.

## Honest notes

This is sanitized demo tooling. It stores local JSON only. No real calendar account, webhook URL, or shared secret is included.
