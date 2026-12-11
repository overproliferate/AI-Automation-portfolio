"""Second Brain core: SQLite schema, search, decide_check. Stdlib only."""
import os, re, sqlite3, json, secrets, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("BRAIN_DB", os.path.join(ROOT, "data", "brain.db"))
TOKEN_PATH = os.environ.get("BRAIN_TOKEN_FILE", os.path.join(ROOT, "data", "api_token"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY, seed_key TEXT UNIQUE,
  domain TEXT NOT NULL,            -- general|personal|fitness|diet|cars|creative|brand_a|brand_b|business|money|ops
  phase INTEGER NOT NULL DEFAULT 1,-- rollout: 1 general+personal/fitness, 2 creative/brand, 3 business/money
  kind TEXT NOT NULL DEFAULT 'principle', -- red_line|principle|heuristic
  title TEXT NOT NULL, body TEXT NOT NULL, keywords TEXT DEFAULT '',
  priority INTEGER NOT NULL DEFAULT 50, -- 1 = highest
  requires_approval INTEGER NOT NULL DEFAULT 0, -- 1 = matching action needs the owner's own OK
  active INTEGER NOT NULL DEFAULT 1,
  source TEXT NOT NULL, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS decisions(
  id INTEGER PRIMARY KEY, seed_key TEXT UNIQUE,
  domain TEXT NOT NULL, phase INTEGER NOT NULL DEFAULT 1,
  situation TEXT NOT NULL, options_considered TEXT DEFAULT '', chosen_option TEXT NOT NULL,
  reasoning TEXT DEFAULT '', outcome TEXT DEFAULT '', date TEXT,
  keywords TEXT DEFAULT '', source TEXT NOT NULL, created_at TEXT);
CREATE TABLE IF NOT EXISTS taste_examples(
  id INTEGER PRIMARY KEY, seed_key TEXT UNIQUE,
  lane TEXT NOT NULL,              -- brand_a|brand_b|personal
  kind TEXT NOT NULL,              -- hook|copy|visual|video_edit|pacing|tone|music|pose|voice|format
  verdict TEXT NOT NULL CHECK(verdict IN ('love','reject')),
  approver TEXT NOT NULL DEFAULT 'owner', -- owner | agent_pick (selected by an agent, not the owner's own verdict)
  title TEXT NOT NULL, why TEXT NOT NULL, ref_path_or_url TEXT DEFAULT '',
  keywords TEXT DEFAULT '', phase INTEGER NOT NULL DEFAULT 2,
  source TEXT NOT NULL, created_at TEXT);
CREATE TABLE IF NOT EXISTS live_priorities(
  id INTEGER PRIMARY KEY, seed_key TEXT UNIQUE,
  area TEXT NOT NULL, phase INTEGER NOT NULL DEFAULT 1,
  label TEXT NOT NULL, value TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'number', -- number|goal|focus|status|note
  as_of TEXT, active INTEGER NOT NULL DEFAULT 1, keywords TEXT DEFAULT '',
  source TEXT NOT NULL, updated_at TEXT);
CREATE TABLE IF NOT EXISTS inbox(  -- raw manual captures / brain dumps, triaged later into the four modules
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, module_hint TEXT DEFAULT '', created_by TEXT DEFAULT 'dashboard',
  source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', created_at TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
  module UNINDEXED, ref_id UNINDEXED, domain UNINDEXED, title, body, keywords,
  tokenize='porter unicode61');
"""

STOP = set("""a an the and or but if then so to of in on at for with by from as is are was were be been being am do does did
should would could can may might will shall i me my we our you your he him his she her it its they them their this that these those
about into over under up down out off again just also not no than too very what which who whom when where why how any some
have has had having get got go going want need let us new make write reply replying asking ask tell give take use using like
""".split())

def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")

def connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA foreign_keys=ON")
    c.executescript(SCHEMA)
    try: os.chmod(DB_PATH, 0o600)
    except OSError: pass
    return c

def get_token():
    if not os.path.exists(TOKEN_PATH):
        os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
        with open(TOKEN_PATH, "w") as f: f.write(secrets.token_urlsafe(32))
        os.chmod(TOKEN_PATH, 0o600)
    return open(TOKEN_PATH).read().strip()

# ---- FTS maintenance -------------------------------------------------------
def _index_row(c, module, row):
    d = dict(row)
    if module == "rule":
        t, b, k, dom = d["title"], d["body"], d["keywords"], d["domain"]
    elif module == "decision":
        t, b, k, dom = d["situation"], " ".join([d["options_considered"], d["chosen_option"], d["reasoning"], d["outcome"]]), d["keywords"], d["domain"]
    elif module == "taste":
        t, b, k, dom = d["title"], d["why"], d["keywords"] + " " + d["kind"] + " " + d["verdict"], d["lane"]
    else:  # priority
        t, b, k, dom = d["label"], d["value"], d["keywords"], d["area"]
    c.execute("DELETE FROM search_fts WHERE module=? AND ref_id=?", (module, d["id"]))
    c.execute("INSERT INTO search_fts(module,ref_id,domain,title,body,keywords) VALUES(?,?,?,?,?,?)", (module, d["id"], dom, t, b, k))

TABLES = {"rule": "rules", "decision": "decisions", "taste": "taste_examples", "priority": "live_priorities"}

def reindex(c):
    c.execute("DELETE FROM search_fts")
    for m, t in TABLES.items():
        for r in c.execute(f"SELECT * FROM {t}"):
            if m in ("rule", "priority") and not r["active"]: continue
            _index_row(c, m, r)
    c.commit()

def fts_query(text):
    toks = [t for t in re.findall(r"[a-z0-9$]+", text.lower()) if t not in STOP and len(t) > 1]
    toks = [t.replace("$", "") for t in toks]
    toks = [t for t in dict.fromkeys(toks) if t]
    return " OR ".join(f'"{t}"' for t in toks)

DOMAIN_ALIASES = {  # a requested domain also matches these stored domains (+ always 'general'/'ops')
    "cars": {"cars"}, "car": {"cars"}, "fitness": {"fitness", "diet", "personal"}, "personal": {"fitness", "diet", "personal"},
    "diet": {"diet", "fitness", "personal"}, "creative": {"creative", "brand_a", "brand_b"},
    "content": {"creative", "brand_a", "brand_b"},
    "brand_a": {"brand_a", "creative"}, "brand_b": {"brand_b", "creative", "business"},
    "business": {"business", "money", "brand_b"},
    "money": {"money", "business"}, "general": set(),
}
ALWAYS = {"general", "ops"}

def _domains(domain):
    if not domain: return None
    d = domain.strip().lower()
    return DOMAIN_ALIASES.get(d, {d}) | ALWAYS

def search(c, query, domain=None, modules=None, limit=10):
    q = fts_query(query)
    if not q: return []
    doms = _domains(domain)
    rows = c.execute("SELECT module, ref_id, domain, title, bm25(search_fts, 0,0,0, 6.0, 2.0, 4.0) AS score "
                     "FROM search_fts WHERE search_fts MATCH ? ORDER BY score LIMIT 200", (q,)).fetchall()
    out = []
    for r in rows:
        if modules and r["module"] not in modules: continue
        if doms and (r["domain"] or "").lower() not in doms and not _lane_ok(r["domain"], doms): continue
        out.append(dict(module=r["module"], id=int(r["ref_id"]), domain=r["domain"], title=r["title"], score=round(-r["score"], 3)))
        if len(out) >= limit: break
    return out

def _lane_ok(dom, doms):
    return (dom or "").lower().replace(" ", "_") in doms

def hydrate(c, module, id):
    r = c.execute(f"SELECT * FROM {TABLES[module]} WHERE id=?", (id,)).fetchone()
    return dict(r) if r else None

MIN_SCORE, RATIO = 4.0, 0.5

def decide_check(c, action, domain=None, limit=5):
    """Return matching rules, similar decisions, taste examples, priorities and a proceed|ask_owner flag."""
    hits = search(c, action, domain, limit=60)
    by = {"rule": [], "decision": [], "taste": [], "priority": []}
    tops = {}
    for h in hits: tops.setdefault(h["module"], h["score"])  # hits are best-first
    for h in hits:
        # relevance gate: absolute floor + share of the best hit in the same module (drops one-word noise matches)
        if h["score"] < MIN_SCORE or h["score"] < RATIO * tops[h["module"]]: continue
        if len(by[h["module"]]) < limit:
            obj = hydrate(c, h["module"], h["id"])
            if obj: obj["_score"] = h["score"]; by[h["module"]].append(obj)
    rules = [r for r in by["rule"] if r["active"]]
    red = [r for r in rules if r["kind"] == "red_line"]
    approvals = [r for r in rules if r["requires_approval"]]
    top = rules[0]["_score"] if rules else 0
    if approvals:
        flag, why = "ask_owner", "Matched rule(s) that need the owner's own OK: " + "; ".join(r["title"] for r in approvals[:3])
    elif not rules:
        flag, why = "ask_owner", "No rule or precedent matched; low confidence. Ask the owner or gather more context before acting."
    elif any(r["_score"] >= 0.6 * top for r in red):
        flag, why = "proceed_if_compliant", "Red lines apply directly: " + "; ".join(r["title"] for r in red[:3]) + ". Go ahead only if the action obeys every one of them; if it would break one, don't do it and ask the owner."
    elif red:
        flag, why = "proceed", "Proceed only inside the matched red lines (constraints below); none require a fresh OK."
    else:
        flag, why = "proceed", "Matched principles/heuristics apply; nothing requires a fresh OK."
    confidence = "high" if top >= 9 else ("medium" if top >= 5 else "low")
    return {
        "action": action, "domain": domain, "flag": flag, "reason": why, "confidence": confidence,
        "constraints": [{"id": r["id"], "title": r["title"], "body": r["body"], "kind": r["kind"],
                         "priority": r["priority"], "requires_approval": bool(r["requires_approval"]),
                         "source": r["source"]} for r in rules],
        "similar_decisions": by["decision"], "taste_examples": by["taste"], "live_priorities": by["priority"],
        "how_to_use": "Follow every constraint. If flag=ask_owner, do the reversible prep work, then ask the owner before the irreversible step.",
    }

# ---- writes ----------------------------------------------------------------
def _insert(c, module, table, data, cols):
    data = {k: v for k, v in data.items() if k in cols}
    ks = list(data)
    cur = c.execute(f"INSERT INTO {table}({','.join(ks)}) VALUES({','.join('?'*len(ks))})", [data[k] for k in ks])
    row = c.execute(f"SELECT * FROM {table} WHERE id=?", (cur.lastrowid,)).fetchone()
    _index_row(c, module, row); c.commit()
    return dict(row)

RULE_COLS = {"seed_key","domain","phase","kind","title","body","keywords","priority","requires_approval","active","source","created_at","updated_at"}
DEC_COLS = {"seed_key","domain","phase","situation","options_considered","chosen_option","reasoning","outcome","date","keywords","source","created_at"}
TASTE_COLS = {"seed_key","lane","kind","verdict","approver","title","why","ref_path_or_url","keywords","phase","source","created_at"}
PRI_COLS = {"seed_key","area","phase","label","value","kind","as_of","active","keywords","source","updated_at"}

def add_rule(c, d):
    d = dict(d); d.setdefault("created_at", now()); d["updated_at"] = now(); d.setdefault("source", "manual capture")
    return _insert(c, "rule", "rules", d, RULE_COLS)
def add_decision(c, d):
    d = dict(d); d.setdefault("created_at", now()); d.setdefault("date", now()[:10]); d.setdefault("source", "manual capture")
    return _insert(c, "decision", "decisions", d, DEC_COLS)
def add_taste(c, d):
    d = dict(d); d.setdefault("created_at", now()); d.setdefault("source", "manual capture")
    return _insert(c, "taste", "taste_examples", d, TASTE_COLS)
def add_priority(c, d):
    d = dict(d); d["updated_at"] = now(); d.setdefault("as_of", now()[:10]); d.setdefault("source", "manual capture")
    return _insert(c, "priority", "live_priorities", d, PRI_COLS)
def add_inbox(c, text, module_hint="", created_by="dashboard", source=None):
    cur = c.execute("INSERT INTO inbox(text,module_hint,created_by,source,created_at) VALUES(?,?,?,?,?)",
                    (text, module_hint, created_by, source or f"owner, manual capture ({created_by}), {now()[:10]}", now()))
    c.commit(); return dict(c.execute("SELECT * FROM inbox WHERE id=?", (cur.lastrowid,)).fetchone())

def update_row(c, module, id, fields):
    table = TABLES[module]
    allowed = {"rule": RULE_COLS, "decision": DEC_COLS, "taste": TASTE_COLS, "priority": PRI_COLS}[module] - {"seed_key", "created_at"}
    f = {k: v for k, v in fields.items() if k in allowed}
    if not f: return None
    if module in ("rule",): f["updated_at"] = now()
    if module == "priority": f["updated_at"] = now()
    c.execute(f"UPDATE {table} SET {','.join(k+'=?' for k in f)} WHERE id=?", list(f.values()) + [id])
    row = c.execute(f"SELECT * FROM {table} WHERE id=?", (id,)).fetchone()
    if not row: return None
    if module in ("rule", "priority") and not row["active"]:
        c.execute("DELETE FROM search_fts WHERE module=? AND ref_id=?", (module, id))
    else: _index_row(c, module, row)
    c.commit(); return dict(row)

def stats(c):
    out = {}
    for m, t in TABLES.items():
        out[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    out["inbox_new"] = c.execute("SELECT COUNT(*) FROM inbox WHERE status='new'").fetchone()[0]
    out["by_phase"] = {t: {str(r[0]): r[1] for r in c.execute(f"SELECT phase,COUNT(*) FROM {t} GROUP BY phase")} for t in TABLES.values()}
    return out

def export_json(c, path):
    data = {t: [dict(r) for r in c.execute(f"SELECT * FROM {t}")] for t in list(TABLES.values()) + ["inbox"]}
    data["exported_at"] = now()
    with open(path, "w") as f: json.dump(data, f, indent=2)
    os.chmod(path, 0o600); return path
