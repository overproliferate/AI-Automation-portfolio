#!/usr/bin/env python3
"""Config-driven B2B prospecting pipeline with brand isolation and a draft-first send gate.

Workflow:
  1. Ingest synthetic prospects and brand configs
  2. Score and qualify
  3. Deduplicate across runs (SQLite)
  4. Enforce brand isolation
  5. Apply a per-brand daily rate limit
  6. Write drafts; auto-send only when policy explicitly approves it

This demo never sends email or messages. Standard library only.

Usage:
  python3 pipeline.py --prospects examples/prospects.json --brands examples/brands.json --db /tmp/leads.db
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SCORE_THRESHOLD = 60
QUALIFYING_SIGNALS = {
    "hiring ops coordinator": 25,
    "manual spreadsheet reporting": 20,
    "evaluating automation": 20,
    "new location opening": 15,
    "inbound demo request": 30,
    "agency overflow": 15,
}


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def load_json(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def prospect_key(prospect: dict) -> str:
    email = normalize_email(prospect.get("email", ""))
    if email:
        return f"email:{email}"
    company = (prospect.get("company") or "").strip().lower()
    name = (prospect.get("contact_name") or "").strip().lower()
    return f"name:{company}|{name}"


def score_prospect(prospect: dict) -> dict:
    score = 10
    reasons = ["base score"]
    if prospect.get("email") and "@" in prospect["email"]:
        score += 15
        reasons.append("has email")
    if prospect.get("role"):
        score += 10
        reasons.append("has role")
    if prospect.get("company"):
        score += 10
        reasons.append("has company")
    for signal in prospect.get("signals") or []:
        weight = QUALIFYING_SIGNALS.get(str(signal).strip().lower())
        if weight:
            score += weight
            reasons.append(f"signal:{signal}")
    score = min(score, 100)
    return {"score": score, "reasons": reasons}


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS seen_prospects (
            prospect_key TEXT PRIMARY KEY,
            brand TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            last_score INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_sends (
            brand TEXT NOT NULL,
            day TEXT NOT NULL,
            count INTEGER NOT NULL,
            PRIMARY KEY (brand, day)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS drafts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            brand TEXT NOT NULL,
            prospect_key TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def already_seen(conn: sqlite3.Connection, key: str) -> bool:
    row = conn.execute("SELECT 1 FROM seen_prospects WHERE prospect_key = ?", (key,)).fetchone()
    return row is not None


def mark_seen(conn: sqlite3.Connection, key: str, brand: str, score: int) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO seen_prospects (prospect_key, brand, first_seen, last_score)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(prospect_key) DO UPDATE SET last_score = excluded.last_score
        """,
        (key, brand, now, score),
    )


def daily_count(conn: sqlite3.Connection, brand: str, day: str) -> int:
    row = conn.execute("SELECT count FROM daily_sends WHERE brand = ? AND day = ?", (brand, day)).fetchone()
    return int(row["count"]) if row else 0


def bump_daily(conn: sqlite3.Connection, brand: str, day: str) -> None:
    conn.execute(
        """
        INSERT INTO daily_sends (brand, day, count) VALUES (?, ?, 1)
        ON CONFLICT(brand, day) DO UPDATE SET count = count + 1
        """,
        (brand, day),
    )


def brand_index(brands_doc: dict) -> dict[str, dict]:
    return {brand["id"]: brand for brand in brands_doc.get("brands", [])}


def send_mode_for(brand: dict) -> str:
    mode = (brand.get("send_mode") or "draft").strip().lower()
    approved = bool(brand.get("auto_send_approved"))
    if mode == "auto" and approved:
        return "auto"
    return "draft"


def isolate_brand(prospect: dict, brands: dict[str, dict]) -> tuple[dict | None, str | None]:
    brand_id = prospect.get("brand")
    if not brand_id:
        return None, "prospect is missing brand"
    brand = brands.get(brand_id)
    if not brand:
        return None, f"unknown brand {brand_id}"
    email = normalize_email(prospect.get("email", ""))
    from_email = normalize_email(brand.get("from_email", ""))
    from_domain = (brand.get("domain") or "").lower()
    if from_email and from_domain and not from_email.endswith("@" + from_domain):
        return None, f"brand {brand_id} from_email is not on {from_domain}"
    for other_id, other in brands.items():
        if other_id == brand_id:
            continue
        other_domain = (other.get("domain") or "").lower()
        other_mail = normalize_email(other.get("from_email", ""))
        haystack = " ".join(
            str(prospect.get(field) or "") for field in ("notes", "source", "mailbox", "from_email")
        ).lower()
        if other_domain and other_domain in haystack:
            return None, f"brand leak: prospect for {brand_id} references {other_id}"
        if other_mail and other_mail in haystack:
            return None, f"brand leak: prospect for {brand_id} references {other_id} mailbox"
        if email and other_domain and email.endswith("@" + other_domain):
            return None, f"brand leak: prospect email belongs to {other_id}"
    return brand, None


def render_draft(prospect: dict, brand: dict, score: dict) -> dict:
    first = (prospect.get("contact_name") or "there").split()[0]
    company = prospect.get("company") or "your team"
    subject = f"{brand['name']}: a short note for {company}"
    body = (
        f"Hi {first},\n\n"
        f"This is a fictional draft from {brand['name']} ({brand['from_email']}). "
        f"We noticed {company} may be dealing with {', '.join(prospect.get('signals') or ['manual work'])}. "
        f"If a short conversation would help, reply to this note.\n\n"
        f"— {brand.get('from_name', brand['name'])}\n"
    )
    return {
        "brand": brand["id"],
        "from_email": brand["from_email"],
        "to_email": prospect.get("email"),
        "subject": subject,
        "body": body,
        "score": score["score"],
        "mode": send_mode_for(brand),
        "status": "draft",
    }


def run_pipeline(
    prospects_doc: dict,
    brands_doc: dict,
    db_path: str | Path,
    *,
    day: str | None = None,
    threshold: int = DEFAULT_SCORE_THRESHOLD,
) -> dict:
    brands = brand_index(brands_doc)
    day = day or utc_today()
    conn = connect(db_path)
    results = {
        "day": day,
        "ingested": 0,
        "qualified": 0,
        "duplicates": 0,
        "rejected": [],
        "rate_limited": [],
        "drafts": [],
        "auto_send_queued": [],
        "sent": [],
    }
    try:
        for prospect in prospects_doc.get("prospects") or []:
            results["ingested"] += 1
            brand, error = isolate_brand(prospect, brands)
            if error:
                results["rejected"].append({"prospect": prospect.get("id"), "reason": error})
                continue
            scored = score_prospect(prospect)
            if scored["score"] < threshold:
                results["rejected"].append(
                    {"prospect": prospect.get("id"), "reason": f"score {scored['score']} below {threshold}"}
                )
                continue
            results["qualified"] += 1
            key = prospect_key(prospect)
            if already_seen(conn, key):
                results["duplicates"] += 1
                continue
            limit = int(brand.get("daily_limit", 0))
            if daily_count(conn, brand["id"], day) >= limit:
                results["rate_limited"].append({"prospect": prospect.get("id"), "brand": brand["id"]})
                continue
            draft = render_draft(prospect, brand, scored)
            conn.execute(
                "INSERT INTO drafts (brand, prospect_key, payload, created_at) VALUES (?, ?, ?, ?)",
                (brand["id"], key, json.dumps(draft), datetime.now(timezone.utc).isoformat()),
            )
            mark_seen(conn, key, brand["id"], scored["score"])
            bump_daily(conn, brand["id"], day)
            results["drafts"].append(draft)
            if draft["mode"] == "auto":
                queued = dict(draft)
                queued["status"] = "queued_for_auto_send"
                results["auto_send_queued"].append(queued)
            # Default and unapproved auto mode stay in draft. This demo never sends.
        conn.commit()
    finally:
        conn.close()
    results["sent"] = []
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Brand-isolated B2B lead outreach pipeline")
    parser.add_argument("--prospects", default=str(HERE / "examples" / "prospects.json"))
    parser.add_argument("--brands", default=str(HERE / "examples" / "brands.json"))
    parser.add_argument("--db", default=str(HERE / "data" / "pipeline.db"))
    parser.add_argument("--day", default=None, help="YYYY-MM-DD; defaults to today UTC")
    parser.add_argument("--threshold", type=int, default=DEFAULT_SCORE_THRESHOLD)
    args = parser.parse_args(argv)

    if args.day:
        date.fromisoformat(args.day)

    report = run_pipeline(
        load_json(args.prospects),
        load_json(args.brands),
        args.db,
        day=args.day,
        threshold=args.threshold,
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
