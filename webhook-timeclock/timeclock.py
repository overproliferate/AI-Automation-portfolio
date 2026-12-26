#!/usr/bin/env python3
"""Signed-webhook timeclock: clock-in/out sessions, atomic JSON state, duration rollups.

Standard library only. Times default to UTC. The webhook secret is read from
TIMECLOCK_WEBHOOK_SECRET and is never stored in this repo.

Usage:
  python3 timeclock.py status
  python3 timeclock.py toggle
  python3 timeclock.py calendar-sync --blocks examples/calendar_blocks.json --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
DEFAULT_STATE = HERE / "data" / "timeclock.json"


def tzinfo():
    name = os.environ.get("TIMECLOCK_TZ", "UTC")
    if name.upper() == "UTC":
        return timezone.utc
    return ZoneInfo(name)


def state_path() -> Path:
    return Path(os.environ.get("TIMECLOCK_STATE", DEFAULT_STATE))


def now() -> datetime:
    return datetime.now(tzinfo())


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tzinfo())
    return dt.astimezone(tzinfo())


def duration_minutes(start: datetime, end: datetime) -> int:
    seconds = max(0.0, (end - start).total_seconds())
    if seconds < 60:
        return 1 if seconds > 0 else 0
    return int(round(seconds / 60.0))


def duration_label(minutes: int) -> str:
    minutes = max(0, int(minutes))
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h 0m"
    return f"{mins}m"


def clean_state() -> dict:
    return {
        "status": "clocked_out",
        "current_session_start": None,
        "sessions": [],
        "last_updated": None,
    }


def load_state(path: Path | None = None) -> dict:
    path = path or state_path()
    if not path.exists():
        state = clean_state()
        save_state(state, path)
        return state
    state = json.loads(path.read_text(encoding="utf-8"))
    state.setdefault("status", "clocked_out")
    state.setdefault("current_session_start", None)
    state.setdefault("sessions", [])
    state.setdefault("last_updated", None)
    if state["status"] not in ("clocked_in", "clocked_out"):
        state["status"] = "clocked_out"
    return state


def save_state(state: dict, path: Path | None = None) -> None:
    path = path or state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="timeclock.", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def week_start(day):
    return day - timedelta(days=day.weekday())


def rollup(state: dict, as_of: datetime | None = None) -> dict:
    as_of = as_of or now()
    today = as_of.date()
    monday = week_start(today)
    sunday = monday + timedelta(days=6)
    today_minutes = 0
    week_minutes = 0
    total_minutes = 0
    for session in state.get("sessions") or []:
        start = parse_iso(session["start"])
        mins = int(session.get("duration_minutes") or 0)
        total_minutes += mins
        day = start.date()
        if day == today:
            today_minutes += mins
        if monday <= day <= sunday:
            week_minutes += mins
    status = state.get("status") or "clocked_out"
    current_start = state.get("current_session_start")
    open_minutes = 0
    if status == "clocked_in" and current_start:
        started = parse_iso(current_start)
        open_minutes = duration_minutes(started, as_of)
        if started.date() == today:
            today_minutes += open_minutes
        if monday <= started.date() <= sunday:
            week_minutes += open_minutes
    return {
        "status": status,
        "current_session_start": current_start if status == "clocked_in" else None,
        "open_minutes": open_minutes,
        "today_minutes": int(today_minutes),
        "week_minutes": int(week_minutes),
        "total_minutes": int(total_minutes),
        "today_label": duration_label(today_minutes),
        "week_label": duration_label(week_minutes),
        "session_count": len(state.get("sessions") or []),
        "last_updated": state.get("last_updated"),
    }


def apply_action(action: str, at: datetime | None = None, path: Path | None = None) -> dict:
    action = (action or "toggle").strip().lower()
    path = path or state_path()
    state = load_state(path)
    at = at or now()
    if action == "status":
        return rollup(state, at)
    if action == "clock_in":
        if state.get("status") == "clocked_in":
            raise ValueError("already clocked in")
        state["status"] = "clocked_in"
        state["current_session_start"] = at.isoformat()
    elif action == "clock_out":
        if state.get("status") != "clocked_in" or not state.get("current_session_start"):
            raise ValueError("not clocked in")
        _close_session(state, at)
    elif action == "toggle":
        if state.get("status") == "clocked_in" and state.get("current_session_start"):
            _close_session(state, at)
        else:
            state["status"] = "clocked_in"
            state["current_session_start"] = at.isoformat()
    else:
        raise ValueError(f"unknown action {action}")
    state["last_updated"] = at.isoformat()
    save_state(state, path)
    return rollup(state, at)


def _close_session(state: dict, at: datetime) -> None:
    start = parse_iso(state["current_session_start"])
    mins = duration_minutes(start, at)
    state["sessions"].append(
        {
            "start": start.isoformat(),
            "end": at.isoformat(),
            "duration_minutes": mins,
            "duration_label": duration_label(mins),
        }
    )
    state["status"] = "clocked_out"
    state["current_session_start"] = None


def webhook_secret() -> bytes:
    secret = os.environ.get("TIMECLOCK_WEBHOOK_SECRET", "")
    if not secret:
        raise RuntimeError("TIMECLOCK_WEBHOOK_SECRET is not set")
    return secret.encode("utf-8")


def sign_body(secret: bytes, body: bytes) -> str:
    digest = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: bytes, body: bytes, header: str | None) -> bool:
    if not header:
        return False
    provided = header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided.split("=", 1)[1].strip()
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    if len(provided) != len(expected):
        return False
    return hmac.compare_digest(provided, expected)


def parse_hhmm(value: str) -> tuple[int, int]:
    hour, minute = value.split(":")
    return int(hour), int(minute)


def expand_blocks(blocks_doc: dict, day) -> list[dict]:
    weekday = day.strftime("%a").lower()[:3]
    expanded = []
    for block in blocks_doc.get("blocks") or []:
        days = [d.lower()[:3] for d in block.get("days") or []]
        if weekday not in days:
            continue
        start_h, start_m = parse_hhmm(block["start"])
        end_h, end_m = parse_hhmm(block["end"])
        start = datetime(day.year, day.month, day.day, start_h, start_m, tzinfo=tzinfo())
        end = datetime(day.year, day.month, day.day, end_h, end_m, tzinfo=tzinfo())
        expanded.append(
            {
                "id": block["id"],
                "title": block["title"],
                "start": start,
                "end": end,
            }
        )
    return expanded


def calendar_sync_dry_run(state: dict, blocks_doc: dict) -> dict:
    """Pair closed work sessions with recurring calendar blocks. Never calls a calendar API."""
    proposals = []
    unmatched = []
    for session in state.get("sessions") or []:
        start = parse_iso(session["start"])
        end = parse_iso(session["end"])
        blocks = expand_blocks(blocks_doc, start.date())
        match = None
        for block in blocks:
            overlap_start = max(start, block["start"])
            overlap_end = min(end, block["end"])
            if overlap_end > overlap_start:
                match = block
                break
        row = {
            "session_start": session["start"],
            "session_end": session["end"],
            "duration_minutes": session.get("duration_minutes"),
            "dry_run": True,
        }
        if match:
            row["calendar_block_id"] = match["id"]
            row["calendar_block_title"] = match["title"]
            row["action"] = "would_link_session_to_block"
            proposals.append(row)
        else:
            row["action"] = "would_create_unplanned_block"
            unmatched.append(row)
    return {
        "dry_run": True,
        "linked": proposals,
        "unplanned": unmatched,
        "note": "Dry run only. No calendar API is called and no events are written.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local timeclock and dry-run calendar sync")
    parser.add_argument("command", choices=["toggle", "status", "clock-in", "clock-out", "calendar-sync"])
    parser.add_argument("--blocks", default=str(HERE / "examples" / "calendar_blocks.json"))
    parser.add_argument("--dry-run", action="store_true", default=True)
    args = parser.parse_args(argv)

    if args.command == "calendar-sync":
        state = load_state()
        blocks = json.loads(Path(args.blocks).read_text(encoding="utf-8"))
        print(json.dumps(calendar_sync_dry_run(state, blocks), indent=2))
        return 0
    action = {"clock-in": "clock_in", "clock-out": "clock_out"}.get(args.command, args.command)
    try:
        slot = apply_action(action)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(json.dumps(slot, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
