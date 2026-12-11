"""Second Brain MCP server (stdio). Reads/writes the local SQLite DB directly, so it works even if the REST API is down.
Launch: python app/mcp_server.py   (stdio transport; run from the second-brain/ folder)"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from typing import Optional
from mcp.server.fastmcp import FastMCP
import brain

mcp = FastMCP("second-brain", instructions=(
    "A private decision system for one owner. QUERY BEFORE YOU RECOMMEND OR ACT: call decide_check with the proposed action first. "
    "Follow every returned constraint. If flag is ask_owner, do the reversible prep, then ask the owner before the irreversible step. "
    "Log real decisions (log_decision) and taste verdicts (log_taste_verdict) as they happen. Never log secrets or sensitive data."))

def _c(): return brain.connect()
def _j(x): return json.dumps(x, indent=2, default=str)

@mcp.tool()
def decide_check(action: str, domain: Optional[str] = None) -> str:
    """Call BEFORE recommending or taking an action. Returns matching rules/red lines, similar past decisions, taste examples, live priorities and a flag: proceed | ask_owner. domain is optional: cars, fitness, diet, personal, creative, business, money, ops."""
    c = _c()
    try: return _j(brain.decide_check(c, action, domain))
    finally: c.close()

@mcp.tool()
def search_brain(query: str, domain: Optional[str] = None, limit: int = 10) -> str:
    """Full-text search across rules, decisions, taste examples and live priorities."""
    c = _c()
    try:
        hits = brain.search(c, query, domain, None, limit)
        return _j([dict(h, item=brain.hydrate(c, h["module"], h["id"])) for h in hits])
    finally: c.close()

@mcp.tool()
def get_rules(domain: Optional[str] = None, kind: Optional[str] = None, phase: Optional[int] = None) -> str:
    """List active rules & red lines. kind: red_line|principle|heuristic. phase: 1 general+personal/fitness, 2 creative/brand, 3 business/money."""
    c = _c()
    try:
        w, p = ["active=1"], []
        if domain: w.append("domain=?"); p.append(domain)
        if kind: w.append("kind=?"); p.append(kind)
        if phase: w.append("phase=?"); p.append(phase)
        return _j([dict(r) for r in c.execute("SELECT * FROM rules WHERE " + " AND ".join(w) + " ORDER BY phase, priority, id", p)])
    finally: c.close()

@mcp.tool()
def get_live_priorities(area: Optional[str] = None) -> str:
    """Current goals, key numbers (goals, budgets, targets) and weekly focus items."""
    c = _c()
    try:
        q, p = "SELECT * FROM live_priorities WHERE active=1", []
        if area: q += " AND area=?"; p.append(area)
        return _j([dict(r) for r in c.execute(q + " ORDER BY phase, area, id", p)])
    finally: c.close()

@mcp.tool()
def list_decisions(domain: Optional[str] = None, limit: int = 20) -> str:
    """Recent logged decisions (situation, options, chosen, reasoning, outcome)."""
    c = _c()
    try:
        q, p = "SELECT * FROM decisions", []
        if domain: q += " WHERE domain=?"; p.append(domain)
        return _j([dict(r) for r in c.execute(q + " ORDER BY date DESC, id DESC LIMIT ?", p + [limit])])
    finally: c.close()

@mcp.tool()
def get_taste(lane: Optional[str] = None, verdict: Optional[str] = None) -> str:
    """Approved (love) vs rejected examples. lane: brand_a|brand_b|personal (free text)."""
    c = _c()
    try:
        w, p = [], []
        if lane: w.append("lane=?"); p.append(lane)
        if verdict: w.append("verdict=?"); p.append(verdict)
        q = "SELECT * FROM taste_examples" + (" WHERE " + " AND ".join(w) if w else "") + " ORDER BY lane, verdict, id"
        return _j([dict(r) for r in c.execute(q, p)])
    finally: c.close()

@mcp.tool()
def log_decision(domain: str, situation: str, chosen_option: str, reasoning: str = "", options_considered: str = "", outcome: str = "", source: str = "agent, logged from chat") -> str:
    """Log a REAL decision the owner made (his words/choice, not a guess). Always include a source such as 'owner, chat, <date>'."""
    c = _c()
    try: return _j(brain.add_decision(c, dict(domain=domain, situation=situation, chosen_option=chosen_option, reasoning=reasoning, options_considered=options_considered, outcome=outcome, source=source, phase=1)))
    finally: c.close()

@mcp.tool()
def log_taste_verdict(lane: str, kind: str, verdict: str, title: str, why: str, ref_path_or_url: str = "", source: str = "owner, chat") -> str:
    """Log the owner's own love|reject verdict on a hook, visual, edit, tone, etc. lane: brand_a|brand_b|personal (free text)."""
    if verdict not in ("love", "reject"): return "error: verdict must be love or reject"
    c = _c()
    try: return _j(brain.add_taste(c, dict(lane=lane, kind=kind, verdict=verdict, title=title, why=why, ref_path_or_url=ref_path_or_url, source=source)))
    finally: c.close()

@mcp.tool()
def capture_note(text: str, module_hint: str = "") -> str:
    """Drop a raw note into the Inbox for the owner to triage into a rule, decision, taste example or priority."""
    c = _c()
    try: return _j(brain.add_inbox(c, text, module_hint, created_by="mcp"))
    finally: c.close()

if __name__ == "__main__":
    mcp.run(transport="stdio")
