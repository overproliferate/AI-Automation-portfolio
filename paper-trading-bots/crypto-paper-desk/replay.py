#!/usr/bin/env python3
"""PAPER-ONLY replay of the entry/exit rules against recorded price ticks (runs/<run>/prices.jsonl, written by sim.py from run 11 on).
Usage: ./venv-paper/bin/python replay.py runs/run11-20261204 [--bounce 3 --crash 30 --dip 15 --stop 25 --size 2.88 --only-scored]
Only recorded ticks are used. A coin whose ticks end before it exits is reported as UNRESOLVED (never guessed).
Limits: ticks exist only while sim.py watched the coin (waiting/open/60 s scan polls/30 min after a skip or close); entries can't be
checked against coins the scanner killed; fills are at the tick price (no slippage), same as sim.py."""
import json, sys, argparse, collections
ap = argparse.ArgumentParser()
ap.add_argument("run"); ap.add_argument("--dip", type=float, default=15); ap.add_argument("--crash", type=float, default=30)
ap.add_argument("--bounce", type=float, default=3); ap.add_argument("--settle", type=float, default=6); ap.add_argument("--min-dd", type=float, default=8)
ap.add_argument("--stop", type=float, default=25); ap.add_argument("--size", type=float, default=2.88); ap.add_argument("--trail", type=float, default=40)
ap.add_argument("--tp", type=float, default=2.0); ap.add_argument("--wait-min", type=float, default=30); ap.add_argument("--only-scored", action="store_true")
a = ap.parse_args()
def fee(u): return 0.10 if u < 5 else (round(u * .02, 4) if u <= 47.5 else .95)
ticks = collections.defaultdict(list)
for l in open(a.run + "/prices.jsonl"):
    try: d = json.loads(l)
    except Exception: continue
    ticks[d["m"]].append(d)
scored = set()
if a.only_scored:
    for l in open(a.run + "/events.jsonl"):
        d = json.loads(l)
        if d["kind"] == "score" and d.get("passed"): scored.add(d["mint"])
tot = 0; n = 0
for m, tk in ticks.items():
    if a.only_scored and m not in scored: continue
    tk.sort(key=lambda d: d["t"]); sym = tk[0].get("s")
    start = tk[0]["t"]; armed = None; low = lowt = None; maxdd = 0; pos = None; res = None
    for i, d in enumerate(tk):
        t, p = d["t"], d["p"]
        if pos is None:
            if t - start > a.wait_min * 60: res = "no entry (wait expired)"; break
            h = max(x["p"] for x in tk[:i + 1] if x["t"] >= t - 600); dd = 100 * (1 - p / h); maxdd = max(maxdd, dd)
            if maxdd > a.crash: res = f"skipped crash -{maxdd:.0f}%"; break
            m5ok = (d.get("s5") or 0) <= 1.5 * (d.get("b5") or 0)
            if armed is None:
                if not (dd >= a.dip and m5ok): continue
                armed = t; low, lowt = p, t
            if p < low: low, lowt = p, t
            if not ((100 * (p / low - 1) >= a.bounce) and t - lowt >= (a.settle if a.bounce > 0 else 0) and dd >= (a.min_dd if a.bounce > 0 else 0) and m5ok): continue
            f = fee(a.size); pos = dict(entry=p, tokens=(a.size - f) / p, peak=p, tp=False, cash=0.0, t=t, dip=dd)
        else:
            if not pos["tp"] and p >= pos["entry"] * a.tp:
                q = pos["tokens"] / 2; g = q * p; pos["cash"] += g - fee(g); pos["tokens"] -= q; pos["tp"] = True; pos["peak"] = p
            if pos["tp"]: pos["peak"] = max(pos["peak"], p)
            if p <= pos["entry"] * (1 - a.stop / 100) or (pos["tp"] and p <= pos["peak"] * (1 - a.trail / 100)):
                g = pos["tokens"] * p; pos["cash"] += g - fee(g); res = f"closed {100 * (p / pos['entry'] - 1):+.0f}% after {t - pos['t']:.0f}s"; break
    if pos and res is None: res = "UNRESOLVED (ticks end while open)"
    if pos:
        pnl = pos["cash"] - a.size if res.startswith("closed") else None
        if pnl is not None: tot += pnl; n += 1
        print(f"{sym or m[:6]:12} bought {pos['entry']:.3e} dip {pos['dip']:.0f}% -> {res}" + (f" P&L ${pnl:+.2f}" if pnl is not None else ""))
    else:
        print(f"{sym or m[:6]:12} {res or 'no entry (ticks ended)'}")
print(f"closed replay trades {n}, P&L ${tot:+.2f} (UNRESOLVED/open ones excluded)")
