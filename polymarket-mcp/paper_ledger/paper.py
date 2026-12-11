#!/usr/bin/env python3
"""Paper ledger for prediction markets. Pretend money only. Never places a real order."""

import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PM_PAPER_DIR", HERE / "data"))  # same default as the MCP server
ACCOUNT = DATA / "account.json"
LEDGER = DATA / "ledger.jsonl"
CT = ZoneInfo("America/Chicago")


def now_ct():
    return datetime.now(CT).strftime("%Y-%m-%d %I:%M %p CT")


def load_account():
    return json.loads(ACCOUNT.read_text())


def save_account(acct):
    ACCOUNT.write_text(json.dumps(acct, indent=2) + "\n")


def read_ledger():
    if not LEDGER.exists():
        return []
    rows = []
    for line in LEDGER.read_text().splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def append_ledger(row):
    with LEDGER.open("a") as f:
        f.write(json.dumps(row) + "\n")


def open_positions(rows):
    opened = {}
    closed = set()
    for row in rows:
        if row.get("event") == "open":
            opened[row["id"]] = row
        elif row.get("event") == "settle":
            closed.add(row["id"])
    return {k: v for k, v in opened.items() if k not in closed}


def next_id(rows):
    n = 0
    for row in rows:
        rid = str(row.get("id", ""))
        if rid.startswith("PM-"):
            try:
                n = max(n, int(rid.split("-", 1)[1]))
            except ValueError:
                pass
    return f"PM-{n + 1:03d}"


def cmd_init(args):
    DATA.mkdir(parents=True, exist_ok=True)
    if ACCOUNT.exists():
        raise SystemExit(f"{ACCOUNT} already exists")
    save_account({"label": "Prediction-market paper account", "currency": "pretend USD",
                  "starting_cash": args.cash, "cash": args.cash, "created_ct": now_ct(), "real_orders": False})
    print(f"Created {ACCOUNT} with pretend cash ${args.cash:.2f}")


def cmd_status(_args):
    acct = load_account()
    rows = read_ledger()
    opens = open_positions(rows)
    settled = [r for r in rows if r.get("event") == "settle"]
    realized = sum(float(r.get("pnl", 0)) for r in settled)
    print(f"Pretend cash: ${acct['cash']:.2f}")
    print(f"Starting pretend cash: ${acct['starting_cash']:.2f}")
    print(f"Open paper positions: {len(opens)}")
    print(f"Settled paper trades: {len(settled)}")
    print(f"Realized paper P&L: ${realized:.2f}")
    for pos in opens.values():
        print(
            f"  {pos['id']} {pos['side'].upper()} {pos['market']} "
            f"@ {pos['price']:.2f} stake ${pos['stake']:.2f}"
        )


def cmd_open(args):
    if args.price <= 0 or args.price >= 1:
        raise SystemExit("price must be between 0 and 1, exclusive")
    if args.stake <= 0:
        raise SystemExit("stake must be positive")
    acct = load_account()
    if args.stake > acct["cash"] + 1e-9:
        raise SystemExit(f"stake ${args.stake:.2f} is more than pretend cash ${acct['cash']:.2f}")
    rows = read_ledger()
    tid = next_id(rows)
    shares = args.stake / args.price
    row = {
        "event": "open",
        "id": tid,
        "saved_ct": now_ct(),
        "market": args.market,
        "side": args.side,
        "price": round(args.price, 4),
        "stake": round(args.stake, 2),
        "shares": round(shares, 4),
        "checklist": args.checklist or "",
        "scope": "paper only",
    }
    acct["cash"] = round(acct["cash"] - args.stake, 2)
    save_account(acct)
    append_ledger(row)
    print(f"Opened {tid}: {args.side.upper()} {args.market} at {args.price:.2f}, stake ${args.stake:.2f}, shares {shares:.4f}")
    print(f"Pretend cash left: ${acct['cash']:.2f}")


def cmd_settle(args):
    rows = read_ledger()
    opens = open_positions(rows)
    if args.id not in opens:
        raise SystemExit(f"{args.id} is not an open paper position")
    pos = opens[args.id]
    won = args.outcome == pos["side"]
    payout = pos["shares"] if won else 0.0
    pnl = payout - pos["stake"]
    acct = load_account()
    acct["cash"] = round(acct["cash"] + payout, 2)
    save_account(acct)
    append_ledger({
        "event": "settle",
        "id": args.id,
        "saved_ct": now_ct(),
        "outcome": args.outcome,
        "won": won,
        "payout": round(payout, 2),
        "pnl": round(pnl, 2),
        "scope": "paper only",
    })
    print(f"Settled {args.id}: outcome {args.outcome}, {'won' if won else 'lost'}, paper P&L ${pnl:.2f}")
    print(f"Pretend cash: ${acct['cash']:.2f}")


def main():
    p = argparse.ArgumentParser(description="Prediction-market paper ledger. No real orders.")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--cash", type=float, default=100.0, help="starting pretend cash")
    sub.add_parser("status")
    o = sub.add_parser("open")
    o.add_argument("--market", required=True)
    o.add_argument("--side", required=True, choices=["yes", "no"])
    o.add_argument("--price", required=True, type=float, help="Share price from 0 to 1")
    o.add_argument("--stake", required=True, type=float)
    o.add_argument("--checklist", default="")
    s = sub.add_parser("settle")
    s.add_argument("--id", required=True)
    s.add_argument("--outcome", required=True, choices=["yes", "no"])
    args = p.parse_args()
    if args.cmd == "init":
        cmd_init(args)
    elif args.cmd == "status":
        cmd_status(args)
    elif args.cmd == "open":
        cmd_open(args)
    elif args.cmd == "settle":
        cmd_settle(args)


if __name__ == "__main__":
    main()
