#!/usr/bin/env python3
"""Summaries for the both-sides BTC paper test. Usage: summarize.py [--day YYYYMMDD] [--since EPOCH] [--all] [--write]"""
import json, glob, os, sys, argparse, datetime as dt, zoneinfo, statistics as S
BASE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.join(BASE, "data")
CT = zoneinfo.ZoneInfo("America/Chicago")
ap = argparse.ArgumentParser(); ap.add_argument("--day"); ap.add_argument("--since", type=float); ap.add_argument("--all", action="store_true"); ap.add_argument("--write", action="store_true")
a = ap.parse_args()

def rd(path):
    out = []
    try:
        for l in open(path):
            try: out.append(json.loads(l))
            except Exception: pass
    except FileNotFoundError: pass
    return out

files = sorted(glob.glob(os.path.join(DATA, "snapshots-*.jsonl")))
if a.day and not a.all: files = [f for f in files if a.day in f]
snaps = [s for f in files for s in rd(f)]
if a.since: snaps = [s for s in snaps if s["t"] >= a.since]
trades = rd(os.path.join(DATA, "trades.jsonl"))
if a.since: trades = [t for t in trades if t.get("t", a.since) >= a.since or t["ev"] == "settle"]
elif a.day and not a.all:
    d0 = dt.datetime.strptime(a.day, "%Y%m%d").replace(tzinfo=CT).timestamp(); d1 = d0 + 86400
    ids = {t["id"] for t in trades if t["ev"] == "open" and d0 <= t["t"] < d1}
    trades = [t for t in trades if (t["ev"] in ("open", "settle") and t["id"] in ids) or (t["ev"].startswith("skip") and d0 <= t["t"] < d1)]

def block(label, rows):
    L = []
    pr = [r for r in rows if "sum" in r]
    L.append(f"### {label}")
    if not rows: return L + ["no snapshots", ""]
    t0 = min(r["t"] for r in rows); t1 = max(r["t"] for r in rows)
    L.append(f"- snapshots: {len(rows)} ({len(pr)} with both asks present); window {dt.datetime.fromtimestamp(t0, CT):%b %d %H:%M} to {dt.datetime.fromtimestamp(t1, CT):%H:%M} CT; markets seen: {len({r['slug'] for r in rows})}")
    if pr:
        g = [r["gross"] for r in pr]; n = [r["net"] for r in pr]
        under = [r for r in pr if r["sum"] < 1 - 1e-9]; un_net = [r for r in pr if r["net"] > 0]; e1 = [r for r in pr if r["net"] >= 0.01]; g1 = [r for r in pr if r["gross"] >= 0.01]
        L.append(f"- sum of asks < $1.00 (gross, 0 fees): {len(under)} ({100*len(under)/len(pr):.2f}%); avg gap when under {S.mean([r['gross'] for r in under]):.4f}, largest {max(g):.4f}" if under else "- sum of asks < $1.00 (gross): 0 times")
        L.append(f"- net edge > 0 after fees: {len(un_net)} ({100*len(un_net)/len(pr):.2f}%); net edge >= 1c: {len(e1)}; gross edge >= 1c: {len(g1)}")
        L.append(f"- avg sum of asks {S.mean(r['sum'] for r in pr):.4f} (median {S.median(r['sum'] for r in pr):.4f}); min sum {min(r['sum'] for r in pr):.4f}; best net edge {max(n):.4f}")
        L.append(f"- avg bid-ask 'round trip' 1 - bid_sum (maker spread to capture): {S.mean(1-r['bid_sum'] for r in pr if 'bid_sum' in r):.4f}" if any('bid_sum' in r for r in pr) else "")
        mir = [r for r in pr if "mirror_ok" in r]
        if mir: L.append(f"- books mirrored (Up ask == 1 - Down bid) in {100*sum(r['mirror_ok'] for r in mir)/len(mir):.1f}% of snapshots")
        for h in ("5m", "15m"):
            q = [r for r in pr if r["h"] == h]
            if q: L.append(f"  - {h}: n={len(q)}, avg sum {S.mean(r['sum'] for r in q):.4f}, under $1: {sum(r['sum']<1-1e-9 for r in q)}, net>=1c: {sum(r['net']>=0.01 for r in q)}")
    L.append("")
    return L

out = ["# Both-sides BTC Up/Down paper test (PAPER ONLY, no real orders)", f"_generated {dt.datetime.now(CT):%Y-%m-%d %H:%M} CT_", ""]
out += block("Snapshots", snaps)
op = [t for t in trades if t["ev"] == "open"]; st = {t["id"]: t for t in trades if t["ev"] == "settle"}
sk = [t for t in trades if t["ev"].startswith("skip")]
out.append("### Simulated trades ($10 flat paper stake, equal shares, depth-walked)")
for model, lab in (("net", "NET model: actual Polymarket taker fee 0.05*p*(1-p)/share"), ("gross", "GROSS model: 0% fees (hypothetical, for comparison)")):
    o = [t for t in op if t["model"] == model]; sset = [st[t["id"]] for t in o if t["id"] in st]
    out.append(f"- **{lab}**: opened {len(o)}, settled {len(sset)}, skipped (depth/min size/walked edge) {len([k for k in sk if k['model']==model])}")
    if o:
        out.append(f"  - avg stake used ${S.mean(t['cost'] for t in o):.2f}; avg shares {S.mean(t['shares'] for t in o):.1f}; avg walked edge {S.mean(t['walked_edge'] for t in o):.4f}")
    if sset:
        pa = sum(s["pnl_A"] for s in sset); pbs = [s["pnl_B"] for s in sset if s["pnl_B"] is not None]
        out.append(f"  - paper P&L, optimistic (both legs fill at the snapshot): ${pa:+.2f}")
        if pbs:
            out.append(f"  - paper P&L, with next-snapshot fill test (leg only counts if still fillable one poll later): ${sum(pbs):+.2f} over {len(pbs)} trades")
            from collections import Counter
            c = Counter(s["legs_B"] for s in sset if s["legs_B"]); n = sum(c.values())
            out.append(f"  - one-leg risk: both legs still fillable {c['both']}/{n}; only one leg {c['up_only']+c['down_only']}/{n} (up_only {c['up_only']}, down_only {c['down_only']}); neither {c['none']}/{n}")
    pend = [t for t in o if t["id"] not in st]
    if pend: out.append(f"  - {len(pend)} trades awaiting settlement")
out.append("")
out += ["Fee source: https://docs.polymarket.com/trading/fees (BTC 5m/15m taker rate 0.05, makers 0); live markets confirm feeSchedule {rate 0.05, exponent 1, takerOnly}.", "Data source: public Polymarket (polymarket.com) CLOB /books + Gamma. Polymarket US also lists BTC 5m markets (single Yes/No book, wider spread); sampled in data/us-check.jsonl.", ""]
txt = "\n".join(l for l in out if l is not None)
if a.write:
    tag = a.day or dt.datetime.now(CT).strftime("%Y%m%d")
    open(os.path.join(BASE, "summaries", f"summary-{tag}.md"), "w").write(txt)
    open(os.path.join(BASE, "summaries", "latest.md"), "w").write(txt)
else: print(txt)
