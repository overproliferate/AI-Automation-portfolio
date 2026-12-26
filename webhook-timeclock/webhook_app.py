"""FastAPI webhook that verifies HMAC-SHA256 signatures and toggles the timeclock.

Bind to localhost. Set TIMECLOCK_WEBHOOK_SECRET in the environment; do not commit it.

  TIMECLOCK_WEBHOOK_SECRET=replace-me uvicorn webhook_app:app --host 127.0.0.1 --port 8830
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import timeclock

app = FastAPI(title="Webhook timeclock", version="1.0", docs_url="/docs", redoc_url=None)


def _secret() -> bytes:
    try:
        return timeclock.webhook_secret()
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e


@app.get("/health")
def health():
    configured = bool(os.environ.get("TIMECLOCK_WEBHOOK_SECRET"))
    return {"ok": True, "secret_configured": configured}


@app.get("/status")
def status():
    return timeclock.rollup(timeclock.load_state())


@app.post("/webhook")
async def webhook(
    request: Request,
    x_timeclock_signature: str | None = Header(default=None, alias="X-Timeclock-Signature"),
):
    body = await request.body()
    secret = _secret()
    if not timeclock.verify_signature(secret, body, x_timeclock_signature):
        raise HTTPException(401, "missing or invalid signature")
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
    except json.JSONDecodeError as e:
        raise HTTPException(400, "body must be JSON") from e
    action = payload.get("action") or "toggle"
    try:
        slot = timeclock.apply_action(action)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "action": action, "slot": slot}
