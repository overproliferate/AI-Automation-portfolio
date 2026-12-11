#!/usr/bin/env python3
"""Smoke test against the example dataset (no server needed): schema, FTS search and decide_check flags."""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["BRAIN_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
sys.path.insert(0, os.path.join(ROOT, "app"))
import brain, seed_example

c = brain.connect(); seed_example.seed(c); brain.reindex(c)
fails = []
def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok: fails.append(name)

check("search finds a rule", any(h["module"] == "rule" for h in brain.search(c, "subscription purchase")))
d = brain.decide_check(c, "buy a new subscription")
check("spend action -> ask_owner", d["flag"] == "ask_owner")
d = brain.decide_check(c, "zebra unicycle quantum")
check("no match -> ask_owner (low confidence)", d["flag"] == "ask_owner" and d["confidence"] == "low")
check("stats count rows", brain.stats(c)["rules"] == len(seed_example.RULES))
print("\nALL PASSED" if not fails else f"\nFAILED: {fails}"); sys.exit(1 if fails else 0)
