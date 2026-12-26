"""Timeclock signature checks, session transitions, rollups, and webhook auth."""
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
CLOCK_DIR = ROOT / "webhook-timeclock"
CLOCK_PATH = CLOCK_DIR / "timeclock.py"

_spec = importlib.util.spec_from_file_location("portfolio_timeclock", CLOCK_PATH)
timeclock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(timeclock)

SECRET = b"example-webhook-secret"
UTC = timezone.utc


def _load_app(monkeypatch, tmp_path):
    monkeypatch.setenv("TIMECLOCK_WEBHOOK_SECRET", SECRET.decode())
    monkeypatch.setenv("TIMECLOCK_STATE", str(tmp_path / "timeclock.json"))
    monkeypatch.setenv("TIMECLOCK_TZ", "UTC")
    sys.path.insert(0, str(CLOCK_DIR))
    if "webhook_app" in sys.modules:
        del sys.modules["webhook_app"]
    if "timeclock" in sys.modules:
        del sys.modules["timeclock"]
    import webhook_app

    return webhook_app.app


def test_signature_valid_invalid_and_missing():
    body = b'{"action":"toggle"}'
    header = timeclock.sign_body(SECRET, body)
    assert timeclock.verify_signature(SECRET, body, header) is True
    assert timeclock.verify_signature(SECRET, body, "sha256=" + ("0" * 64)) is False
    assert timeclock.verify_signature(SECRET, body, None) is False
    assert timeclock.verify_signature(SECRET, body, "") is False
    assert timeclock.verify_signature(SECRET, b'{"action":"status"}', header) is False


def test_clock_in_out_and_rollup(tmp_path, monkeypatch):
    monkeypatch.setenv("TIMECLOCK_TZ", "UTC")
    path = tmp_path / "state.json"
    start = datetime(2026, 4, 6, 9, 0, tzinfo=UTC)  # Monday
    mid = start + timedelta(minutes=90)
    first = timeclock.apply_action("clock_in", at=start, path=path)
    assert first["status"] == "clocked_in"
    closed = timeclock.apply_action("clock_out", at=mid, path=path)
    assert closed["status"] == "clocked_out"
    assert closed["session_count"] == 1
    assert closed["total_minutes"] == 90
    assert closed["today_minutes"] == 90
    assert closed["week_minutes"] == 90
    state = timeclock.load_state(path)
    assert state["sessions"][0]["duration_label"] == "1h 30m"


def test_toggle_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("TIMECLOCK_TZ", "UTC")
    path = tmp_path / "state.json"
    t0 = datetime(2026, 4, 7, 10, 0, tzinfo=UTC)
    timeclock.apply_action("toggle", at=t0, path=path)
    out = timeclock.apply_action("toggle", at=t0 + timedelta(minutes=45), path=path)
    assert out["status"] == "clocked_out"
    assert out["total_minutes"] == 45


def test_clock_out_without_clock_in_raises(tmp_path):
    path = tmp_path / "state.json"
    try:
        timeclock.apply_action("clock_out", at=datetime(2026, 4, 7, 10, 0, tzinfo=UTC), path=path)
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "not clocked in" in str(exc)


def test_atomic_save_round_trip(tmp_path):
    path = tmp_path / "nested" / "state.json"
    state = timeclock.clean_state()
    state["status"] = "clocked_out"
    timeclock.save_state(state, path)
    loaded = timeclock.load_state(path)
    assert loaded["status"] == "clocked_out"
    leftovers = list(path.parent.glob("timeclock.*.json"))
    assert leftovers == []


def test_calendar_dry_run_pairs_overlapping_block(monkeypatch):
    monkeypatch.setenv("TIMECLOCK_TZ", "UTC")
    blocks = json.loads((CLOCK_DIR / "examples" / "calendar_blocks.json").read_text(encoding="utf-8"))
    state = timeclock.clean_state()
    state["sessions"] = [
        {
            "start": "2026-04-06T09:15:00+00:00",
            "end": "2026-04-06T10:45:00+00:00",
            "duration_minutes": 90,
        },
        {
            "start": "2026-04-06T18:00:00+00:00",
            "end": "2026-04-06T18:30:00+00:00",
            "duration_minutes": 30,
        },
    ]
    report = timeclock.calendar_sync_dry_run(state, blocks)
    assert report["dry_run"] is True
    assert report["linked"][0]["calendar_block_id"] == "deep-work-am"
    assert report["unplanned"][0]["action"] == "would_create_unplanned_block"


def test_webhook_rejects_missing_and_invalid_signature(tmp_path, monkeypatch):
    app = _load_app(monkeypatch, tmp_path)
    client = TestClient(app)
    body = json.dumps({"action": "toggle"}).encode()
    missing = client.post("/webhook", content=body, headers={"Content-Type": "application/json"})
    assert missing.status_code == 401
    bad = client.post(
        "/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Timeclock-Signature": "sha256=deadbeef"},
    )
    assert bad.status_code == 401


def test_webhook_toggle_with_valid_signature(tmp_path, monkeypatch):
    app = _load_app(monkeypatch, tmp_path)
    client = TestClient(app)
    body = json.dumps({"action": "clock_in"}).encode()
    headers = {
        "Content-Type": "application/json",
        "X-Timeclock-Signature": timeclock.sign_body(SECRET, body),
    }
    res = client.post("/webhook", content=body, headers=headers)
    assert res.status_code == 200
    assert res.json()["slot"]["status"] == "clocked_in"
    status = client.get("/status")
    assert status.json()["status"] == "clocked_in"


def test_health_reports_secret_configured(tmp_path, monkeypatch):
    app = _load_app(monkeypatch, tmp_path)
    client = TestClient(app)
    body = client.get("/health").json()
    assert body["ok"] is True
    assert body["secret_configured"] is True
