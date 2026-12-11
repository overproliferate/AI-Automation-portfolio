"""Second Brain local REST API + dashboard. Binds 127.0.0.1 only (see scripts/start.sh)."""
import os, sys, hmac
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, Header, Request, Query
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
import brain

TOKEN = brain.get_token()
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
app = FastAPI(title="Second Brain", version="1.0", docs_url="/docs", redoc_url=None)

@app.middleware("http")
async def local_only(request: Request, call_next):
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    client = request.client.host if request.client else ""
    if host not in ALLOWED_HOSTS or client not in ("127.0.0.1", "::1"):
        return JSONResponse({"error": "localhost only"}, status_code=403)  # also blocks DNS-rebinding
    return await call_next(request)

def auth(authorization: Optional[str] = Header(None), x_brain_token: Optional[str] = Header(None)):
    tok = x_brain_token or (authorization[7:] if authorization and authorization.lower().startswith("bearer ") else "")
    if not hmac.compare_digest(tok or "", TOKEN):
        raise HTTPException(401, "missing or bad token (header X-Brain-Token or Authorization: Bearer <token>)")

def db():
    c = brain.connect()
    try: yield c
    finally: c.close()

class RuleIn(BaseModel):
    domain: str; title: str; body: str
    phase: int = 1; kind: str = "principle"; keywords: str = ""; priority: int = 50
    requires_approval: int = 0; active: int = 1; source: str = "owner, manual capture"
class DecisionIn(BaseModel):
    domain: str; situation: str; chosen_option: str
    options_considered: str = ""; reasoning: str = ""; outcome: str = ""; date: Optional[str] = None
    phase: int = 1; keywords: str = ""; source: str = "agent, logged from chat"
class TasteIn(BaseModel):
    lane: str; kind: str; verdict: str; title: str; why: str
    ref_path_or_url: str = ""; approver: str = "owner"; keywords: str = ""; phase: int = 2
    source: str = "owner, manual capture"
class PriorityIn(BaseModel):
    area: str; label: str; value: str
    kind: str = "focus"; phase: int = 1; as_of: Optional[str] = None; keywords: str = ""; source: str = "owner, manual capture"
class DecideIn(BaseModel):
    action: str; domain: Optional[str] = None; limit: int = 5
class CaptureIn(BaseModel):
    text: str; module_hint: str = ""; created_by: str = "dashboard"

@app.get("/health")
def health():
    return {"ok": True, "service": "second-brain", "bind": "127.0.0.1"}

@app.get("/api/stats", dependencies=[Depends(auth)])
def stats(c=Depends(db)): return brain.stats(c)

@app.get("/api/search", dependencies=[Depends(auth)])
def search(q: str, domain: Optional[str] = None, modules: Optional[str] = None, limit: int = 10, c=Depends(db)):
    mods = set(modules.split(",")) if modules else None
    hits = brain.search(c, q, domain, mods, limit)
    return {"query": q, "results": [dict(h, **{"item": brain.hydrate(c, h["module"], h["id"])}) for h in hits]}

@app.post("/api/decide_check", dependencies=[Depends(auth)])
def decide_check(body: DecideIn, c=Depends(db)): return brain.decide_check(c, body.action, body.domain, body.limit)

def _list(c, table, where, params, order, limit):
    sql = f"SELECT * FROM {table}" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order} LIMIT ?"
    return [dict(r) for r in c.execute(sql, params + [limit])]

@app.get("/api/rules", dependencies=[Depends(auth)])
def list_rules(domain: Optional[str] = None, phase: Optional[int] = None, kind: Optional[str] = None,
               active: Optional[int] = 1, limit: int = 200, c=Depends(db)):
    w, p = [], []
    if domain: w.append("domain=?"); p.append(domain)
    if phase: w.append("phase=?"); p.append(phase)
    if kind: w.append("kind=?"); p.append(kind)
    if active is not None: w.append("active=?"); p.append(active)
    return _list(c, "rules", w, p, "phase, priority, id", limit)
@app.post("/api/rules", dependencies=[Depends(auth)])
def new_rule(b: RuleIn, c=Depends(db)): return brain.add_rule(c, b.model_dump())
@app.patch("/api/rules/{id}", dependencies=[Depends(auth)])
def patch_rule(id: int, fields: dict, c=Depends(db)):
    r = brain.update_row(c, "rule", id, fields)
    if not r: raise HTTPException(404, "not found or no editable fields")
    return r

@app.get("/api/decisions", dependencies=[Depends(auth)])
def list_decisions(domain: Optional[str] = None, limit: int = 100, c=Depends(db)):
    return _list(c, "decisions", ["domain=?"] if domain else [], [domain] if domain else [], "date DESC, id DESC", limit)
@app.post("/api/decisions", dependencies=[Depends(auth)])
def new_decision(b: DecisionIn, c=Depends(db)): return brain.add_decision(c, b.model_dump())
@app.patch("/api/decisions/{id}", dependencies=[Depends(auth)])
def patch_decision(id: int, fields: dict, c=Depends(db)):
    r = brain.update_row(c, "decision", id, fields)
    if not r: raise HTTPException(404, "not found or no editable fields")
    return r

@app.get("/api/taste", dependencies=[Depends(auth)])
def list_taste(lane: Optional[str] = None, verdict: Optional[str] = None, limit: int = 200, c=Depends(db)):
    w, p = [], []
    if lane: w.append("lane=?"); p.append(lane)
    if verdict: w.append("verdict=?"); p.append(verdict)
    return _list(c, "taste_examples", w, p, "lane, verdict, id", limit)
@app.post("/api/taste", dependencies=[Depends(auth)])
def new_taste(b: TasteIn, c=Depends(db)):
    if b.verdict not in ("love", "reject"): raise HTTPException(422, "verdict must be love|reject")
    return brain.add_taste(c, b.model_dump())
@app.patch("/api/taste/{id}", dependencies=[Depends(auth)])
def patch_taste(id: int, fields: dict, c=Depends(db)):
    r = brain.update_row(c, "taste", id, fields)
    if not r: raise HTTPException(404, "not found or no editable fields")
    return r

@app.get("/api/priorities", dependencies=[Depends(auth)])
def list_priorities(area: Optional[str] = None, active: Optional[int] = 1, limit: int = 200, c=Depends(db)):
    w, p = [], []
    if area: w.append("area=?"); p.append(area)
    if active is not None: w.append("active=?"); p.append(active)
    return _list(c, "live_priorities", w, p, "phase, area, id", limit)
@app.post("/api/priorities", dependencies=[Depends(auth)])
def new_priority(b: PriorityIn, c=Depends(db)): return brain.add_priority(c, b.model_dump())
@app.patch("/api/priorities/{id}", dependencies=[Depends(auth)])
def patch_priority(id: int, fields: dict, c=Depends(db)):
    r = brain.update_row(c, "priority", id, fields)
    if not r: raise HTTPException(404, "not found or no editable fields")
    return r

@app.post("/api/capture", dependencies=[Depends(auth)])
def capture(b: CaptureIn, c=Depends(db)):
    if not b.text.strip(): raise HTTPException(422, "empty text")
    return brain.add_inbox(c, b.text.strip(), b.module_hint, b.created_by)
@app.get("/api/inbox", dependencies=[Depends(auth)])
def inbox(status: Optional[str] = "new", limit: int = 100, c=Depends(db)):
    return _list(c, "inbox", ["status=?"] if status else [], [status] if status else [], "id DESC", limit)
@app.patch("/api/inbox/{id}", dependencies=[Depends(auth)])
def inbox_status(id: int, fields: dict, c=Depends(db)):
    st = fields.get("status")
    if st not in ("new", "triaged", "dismissed"): raise HTTPException(422, "status must be new|triaged|dismissed")
    c.execute("UPDATE inbox SET status=? WHERE id=?", (st, id)); c.commit()
    return {"id": id, "status": st}

@app.post("/api/export", dependencies=[Depends(auth)])
def export(c=Depends(db)):
    path = os.path.join(brain.ROOT, "exports", f"brain-export-{brain.now()[:10]}.json")
    return {"path": brain.export_json(c, path)}

@app.get("/", response_class=HTMLResponse)
def dashboard():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")) as f:
        return f.read()
