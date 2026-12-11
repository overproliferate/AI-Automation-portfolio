"""EXAMPLE DATA ONLY. Every row below is fictional and exists to demo the schema and the decide_check logic.
It is not real rules, decisions or preferences of any person. Replace it with your own data.

Usage: python app/seed_example.py            (creates data/brain.db if empty)
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brain

SRC = "EXAMPLE DATA (fictional)"

RULES = [
    dict(seed_key="ex-rule-1", domain="general", phase=1, kind="red_line", title="Ask before spending money",
         body="Any purchase or subscription change needs explicit approval from the owner before it happens.",
         keywords="spend purchase buy subscription pay checkout money", priority=1, requires_approval=1, source=SRC),
    dict(seed_key="ex-rule-2", domain="general", phase=1, kind="principle", title="Do reversible prep first",
         body="Prepare drafts and research first. Stop before anything irreversible (send, post, delete, pay).",
         keywords="draft send post delete prepare irreversible email message", priority=5, source=SRC),
    dict(seed_key="ex-rule-3", domain="cars", phase=1, kind="heuristic", title="Prefer email over phone calls with sellers",
         body="Example heuristic: keep seller negotiations in writing so numbers are documented.",
         keywords="dealer seller call phone email negotiate price", priority=20, source=SRC),
    dict(seed_key="ex-rule-4", domain="creative", phase=2, kind="principle", title="Keep brands separate",
         body="Example: never cross-link or mention one brand inside another brand's content.",
         keywords="brand separate cross link mention content post", priority=10, source=SRC),
]
DECISIONS = [
    dict(seed_key="ex-dec-1", domain="general", phase=1, situation="Choose a note-taking tool",
         options_considered="Plain markdown files; a hosted notes app", chosen_option="Plain markdown files",
         reasoning="Portable, searchable, and no vendor lock-in.", outcome="(example) still in use", date="2026-01-01",
         keywords="notes tool markdown choose", source=SRC),
]
TASTE = [
    dict(seed_key="ex-taste-1", lane="brand_a", kind="hook", verdict="love", approver="owner",
         title="Hook that states a concrete number", why="Specific numbers feel credible.", keywords="hook number specific", phase=2, source=SRC),
    dict(seed_key="ex-taste-2", lane="brand_a", kind="hook", verdict="reject", approver="owner",
         title="Vague hype hook", why="Sounds like every other post.", keywords="hook vague hype", phase=2, source=SRC),
]
PRIORITIES = [
    dict(seed_key="ex-pri-1", area="work", phase=1, label="Weekly focus", value="Ship the portfolio demo", kind="focus",
         as_of="2026-01-01", keywords="focus weekly ship portfolio", source=SRC),
]

def seed(c):
    for r in RULES: brain.add_rule(c, r)
    for d in DECISIONS: brain.add_decision(c, d)
    for t in TASTE: brain.add_taste(c, t)
    for p in PRIORITIES: brain.add_priority(c, p)
    brain.add_inbox(c, "Example inbox note: try the decide_check tool.", "rule", "seed", SRC)

if __name__ == "__main__":
    c = brain.connect()
    if c.execute("SELECT COUNT(*) FROM rules").fetchone()[0]:
        print("db already has rules; not seeding")
    else:
        seed(c); brain.reindex(c); print("seeded example data:", brain.stats(c))
