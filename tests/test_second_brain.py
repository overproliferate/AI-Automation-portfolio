"""Seed the fictional example data, then exercise search and the localhost API."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "second-brain" / "app"
_TMP = tempfile.mkdtemp(prefix="sb-test-")
os.environ["BRAIN_DB"] = str(Path(_TMP) / "brain.db")
os.environ["BRAIN_TOKEN_FILE"] = str(Path(_TMP) / "api_token")
sys.path.insert(0, str(APP))

import api
import brain
import seed_example

_CONN = brain.connect()
seed_example.seed(_CONN)
brain.reindex(_CONN)


def _request(method, path, *, headers=None, params=None, json_body=None, client_host="127.0.0.1"):
    async def run():
        transport = httpx.ASGITransport(app=api.app, client=(client_host, 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await client.request(method, path, headers=headers, params=params, json=json_body)

    return asyncio.run(run())


def test_search_finds_the_example_spend_rule():
    hits = brain.search(_CONN, "subscription purchase")
    assert any(hit["module"] == "rule" for hit in hits)
    res = _request("GET", "/api/search", params={"q": "subscription purchase"}, headers={"X-Brain-Token": api.TOKEN})
    assert res.status_code == 200
    body = res.json()
    assert body["query"] == "subscription purchase"
    assert any(hit["module"] == "rule" and "spend" in hit["title"].lower() for hit in body["results"])
    assert body["results"][0]["item"]["source"].startswith("EXAMPLE DATA")


def test_decide_check_api_flags_a_purchase():
    res = _request(
        "POST",
        "/api/decide_check",
        json_body={"action": "buy a new subscription"},
        headers={"X-Brain-Token": api.TOKEN},
    )
    body = res.json()
    assert res.status_code == 200
    assert body["flag"] == "ask_owner"
    spend = next(item for item in body["constraints"] if "spend" in item["title"].lower())
    assert spend["priority"] == 1


def test_decide_check_api_low_confidence_when_nothing_matches():
    res = _request(
        "POST",
        "/api/decide_check",
        json_body={"action": "zebra unicycle quantum"},
        headers={"X-Brain-Token": api.TOKEN},
    )
    body = res.json()
    assert body["flag"] == "ask_owner"
    assert body["confidence"] == "low"


def test_stats_count_the_seeded_rows():
    res = _request("GET", "/api/stats", headers={"X-Brain-Token": api.TOKEN})
    assert res.status_code == 200
    assert res.json()["rules"] == len(seed_example.RULES)
    assert res.json()["decisions"] == len(seed_example.DECISIONS)


def test_missing_token_is_rejected():
    res = _request("GET", "/api/stats")
    assert res.status_code == 401


def test_non_local_client_is_rejected():
    res = _request("GET", "/health", client_host="198.51.100.8")
    assert res.status_code == 403


def test_dashboard_and_health_are_local():
    health = _request("GET", "/health")
    page = _request("GET", "/")
    assert health.status_code == 200
    assert health.json()["service"] == "second-brain"
    assert page.status_code == 200
    assert "Second Brain" in page.text
