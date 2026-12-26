"""Lead pipeline tests with synthetic fixtures and a temporary SQLite state file."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPE_PATH = ROOT / "lead-outreach-pipeline" / "pipeline.py"
PROSPECTS = ROOT / "lead-outreach-pipeline" / "examples" / "prospects.json"
BRANDS = ROOT / "lead-outreach-pipeline" / "examples" / "brands.json"

_spec = importlib.util.spec_from_file_location("portfolio_lead_pipeline", PIPE_PATH)
pipeline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pipeline)


def _docs():
    return (
        json.loads(PROSPECTS.read_text(encoding="utf-8")),
        json.loads(BRANDS.read_text(encoding="utf-8")),
    )


def test_example_fixtures_are_synthetic():
    prospects, brands = _docs()
    assert "EXAMPLE DATA" in prospects["note"]
    assert "EXAMPLE DATA" in brands["note"]
    for prospect in prospects["prospects"]:
        assert prospect["email"].endswith("@example.com")
    for brand in brands["brands"]:
        assert brand["domain"].endswith(".example")
        assert brand["from_email"].endswith("@" + brand["domain"])


def test_scoring_qualifies_strong_signals():
    scored = pipeline.score_prospect(
        {
            "email": "jordan.hale@example.com",
            "role": "Operations lead",
            "company": "Harbor and Pine Workshop",
            "signals": ["hiring ops coordinator", "manual spreadsheet reporting"],
        }
    )
    assert scored["score"] >= 60


def test_low_signal_prospect_is_rejected(tmp_path):
    prospects, brands = _docs()
    report = pipeline.run_pipeline(prospects, brands, tmp_path / "pipe.db", day="2026-04-01")
    rejected_ids = {row["prospect"] for row in report["rejected"]}
    assert "p-2002" in rejected_ids


def test_brand_leak_is_rejected(tmp_path):
    prospects, brands = _docs()
    report = pipeline.run_pipeline(prospects, brands, tmp_path / "pipe.db", day="2026-04-01")
    leak = next(row for row in report["rejected"] if row["prospect"] == "p-9001")
    assert "brand leak" in leak["reason"]
    assert all(draft["brand"] != "acme-studio" or "northstar" not in draft["from_email"] for draft in report["drafts"])


def test_drafts_use_the_prospect_brand_mailbox(tmp_path):
    prospects, brands = _docs()
    report = pipeline.run_pipeline(prospects, brands, tmp_path / "pipe.db", day="2026-04-01")
    assert report["drafts"]
    for draft in report["drafts"]:
        if draft["brand"] == "acme-studio":
            assert draft["from_email"] == "alex@acme-studio.example"
        if draft["brand"] == "northstar-ops":
            assert draft["from_email"] == "sam@northstar-ops.example"
        assert draft["status"] == "draft"
        assert draft["mode"] == "draft"


def test_default_send_mode_is_draft_even_when_brand_says_auto(tmp_path):
    prospects, brands = _docs()
    report = pipeline.run_pipeline(prospects, brands, tmp_path / "pipe.db", day="2026-04-01")
    northstar = [d for d in report["drafts"] if d["brand"] == "northstar-ops"]
    assert northstar
    assert all(d["mode"] == "draft" for d in northstar)
    assert report["auto_send_queued"] == []
    assert report["sent"] == []


def test_auto_send_queues_only_when_explicitly_approved(tmp_path):
    prospects, brands = _docs()
    for brand in brands["brands"]:
        if brand["id"] == "northstar-ops":
            brand["send_mode"] = "auto"
            brand["auto_send_approved"] = True
            brand["daily_limit"] = 5
    report = pipeline.run_pipeline(prospects, brands, tmp_path / "pipe.db", day="2026-04-01")
    assert report["auto_send_queued"]
    assert all(item["brand"] == "northstar-ops" for item in report["auto_send_queued"])
    assert report["sent"] == []


def test_cross_run_dedup(tmp_path):
    prospects, brands = _docs()
    db = tmp_path / "pipe.db"
    first = pipeline.run_pipeline(prospects, brands, db, day="2026-04-01")
    second = pipeline.run_pipeline(prospects, brands, db, day="2026-04-02")
    assert first["drafts"]
    drafted = {draft["to_email"] for draft in first["drafts"]}
    assert second["duplicates"] >= len(first["drafts"])
    assert drafted.isdisjoint({draft["to_email"] for draft in second["drafts"]})


def test_per_brand_daily_rate_limit(tmp_path):
    prospects, brands = _docs()
    report = pipeline.run_pipeline(prospects, brands, tmp_path / "pipe.db", day="2026-04-01")
    acme_drafts = [d for d in report["drafts"] if d["brand"] == "acme-studio"]
    assert len(acme_drafts) <= 2
    # p-1001 and p-1002 qualify; p-1003 may also qualify and then hit the cap of 2.
    assert report["rate_limited"] or len(acme_drafts) < 3
    limited_brands = {row["brand"] for row in report["rate_limited"]}
    if "p-1003" not in {row["prospect"] for row in report["rejected"]}:
        assert "acme-studio" in limited_brands or len(acme_drafts) == 2
