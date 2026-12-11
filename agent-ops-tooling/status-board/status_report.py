#!/usr/bin/env python3
"""Builds one Markdown overview from per-agent status JSON files (see SCHEMA.md).

  python3 status_report.py [--dir status] [--out report.md] [--stale-hours 48]

Standard library only. Scrubs obvious sensitive patterns (SSN-like, phone, email, card, long digit runs) from every string and
withholds any line containing a sensitive keyword. Prints WARN lines for unreadable files and withheld text.
"""
import argparse, glob, json, os, re, sys
from datetime import datetime, timedelta, timezone

PATTERNS = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[removed]"),                                           # SSN-like
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[removed]"),                                       # email
    (re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)"), "[removed]"),   # phone
    (re.compile(r"\b(?:\d{4}[ -]){3}\d{4}\b"), "[removed]"),                                         # card
    (re.compile(r"\b\d{9,}\b"), "[removed]"),                                                         # long digit runs
]
KEYWORDS = re.compile(r"password|passcode|backup code|one-time code|\bOTP\b|api key|secret|token|routing number|account number", re.I)
warns = []

def clean(s, where=""):
    s = "" if s is None else str(s)
    for rx, rep in PATTERNS:
        s = rx.sub(rep, s)
    if KEYWORDS.search(s):
        warns.append(f"WARN withheld (sensitive keyword) in {where}")
        return "Details withheld (sensitive); ask the agent"
    return s

def parse_dt(s):
    try:
        d = datetime.fromisoformat(str(s))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples"))
    ap.add_argument("--out", default="-")
    ap.add_argument("--stale-hours", type=float, default=48)
    a = ap.parse_args()
    now = datetime.now(timezone.utc); cutoff = now - timedelta(hours=a.stale_hours)
    rows, tasks = [], []
    for p in sorted(glob.glob(os.path.join(a.dir, "*.json"))):
        slug = os.path.basename(p)[:-5]
        if slug.startswith("_"):
            continue
        try:
            d = json.load(open(p))
        except Exception as e:
            warns.append(f"WARN cannot read {p}: {e}"); continue
        if not d.get("agent"):
            continue
        name = clean(d["agent"], slug); up = parse_dt(d.get("updated_at"))
        ot = d.get("open_tasks") or []
        rows.append((name, clean(d.get("summary"), name), len(ot), sum(1 for t in ot if t.get("waiting_on") == "owner"),
                     up.strftime("%Y-%m-%d %H:%M") if up else "n/a", up is None or up < cutoff))
        for t in ot:
            tasks.append((t.get("due") or "9999", name, clean(t.get("title"), name), t.get("status", "queued"),
                          t.get("waiting_on", "none"), clean(t.get("waiting_for"), name) or "-"))
    out = ["# Agent status overview", "", f"_Generated {now.strftime('%Y-%m-%d %H:%M UTC')} from {len(rows)} status files._", "",
           "| Agent | Focus | Open | Waiting on owner | Updated | Stale |", "|---|---|---|---|---|---|"]
    out += [f"| {n} | {s} | {o} | {w} | {u} | {'yes' if st else ''} |" for n, s, o, w, u, st in rows]
    out += ["", "## Open tasks (by due date)", "", "| Due | Agent | Task | Status | Waiting on | For |", "|---|---|---|---|---|---|"]
    out += [f"| {'' if due == '9999' else due} | {n} | {t} | {s} | {w} | {f} |" for due, n, t, s, w, f in sorted(tasks)]
    text = "\n".join(out) + "\n"
    (sys.stdout.write(text) if a.out == "-" else open(a.out, "w").write(text))
    for w in warns:
        print(w, file=sys.stderr)

if __name__ == "__main__":
    main()
