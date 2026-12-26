"""Offline tests for the site smoke tester. Fake transport only; no live network."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMOKE_PATH = ROOT / "site-smoke-tester" / "smoke_test.py"
EXAMPLE_CONFIG = ROOT / "site-smoke-tester" / "sites.example.json"

_spec = importlib.util.spec_from_file_location("portfolio_smoke_test", SMOKE_PATH)
smoke = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(smoke)

ROBOTS_OK = b"User-agent: *\nAllow: /\nSitemap: https://acme-studio.example/sitemap.xml\n"
SITEMAP_OK = b"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://acme-studio.example/</loc></url>
  <url><loc>https://acme-studio.example/work</loc></url>
</urlset>
"""
HTML_OK = b"<!doctype html><html><head><title>Acme Studio</title></head><body>Example studio</body></html>"
HTML_NOINDEX = b'<!doctype html><html><head><meta name="robots" content="noindex"></head><body>Private</body></html>'


class FakeTransport:
    def __init__(self, pages, tls=None):
        self.pages = pages
        self.tls = tls or {"ok": True, "detail": "TLSv1.3; 80 days left", "days_remaining": 80}
        self.calls = []

    def fetch(self, url, method="GET", timeout=20.0):
        self.calls.append((method, url))
        page = self.pages.get(url)
        if page is None:
            return {
                "url": url,
                "method": method,
                "status": None,
                "headers": {},
                "body": b"",
                "latency_ms": 12.0,
                "error": f"no fixture for {url}",
            }
        out = {
            "url": url,
            "method": method,
            "status": page.get("status", 200),
            "headers": dict(page.get("headers") or {}),
            "body": page.get("body", b""),
            "latency_ms": page.get("latency_ms", 40.0),
            "error": page.get("error"),
        }
        return out

    def tls_check(self, host, min_days):
        self.calls.append(("TLS", host, min_days))
        return dict(self.tls)


def _public_site():
    return {
        "name": "acme-studio",
        "base_url": "https://acme-studio.example",
        "visibility": "public",
        "check_www_redirect": True,
        "routes": [{"path": "/", "expect_status": 200}],
        "robots": {"required": True},
        "sitemap": {"required": True},
    }


def _healthy_pages(**overrides):
    pages = {
        "https://acme-studio.example/": {
            "status": 200,
            "headers": {"content-type": "text/html; charset=utf-8"},
            "body": HTML_OK,
            "latency_ms": 80.0,
        },
        "https://www.acme-studio.example/": {
            "status": 301,
            "headers": {"location": "https://acme-studio.example/"},
            "body": b"",
            "latency_ms": 30.0,
        },
        "https://acme-studio.example/robots.txt": {
            "status": 200,
            "headers": {"content-type": "text/plain"},
            "body": ROBOTS_OK,
            "latency_ms": 20.0,
        },
        "https://acme-studio.example/sitemap.xml": {
            "status": 200,
            "headers": {"content-type": "application/xml"},
            "body": SITEMAP_OK,
            "latency_ms": 25.0,
        },
    }
    pages.update(overrides)
    return pages


def _results_by_check(results):
    return {row["check"]: row for row in results}


def test_example_config_is_fictional_and_complete():
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    names = {site["name"] for site in config["sites"]}
    assert names == {"acme-studio", "northstar-ops"}
    for site in config["sites"]:
        assert site["base_url"].endswith(".example")


def test_healthy_public_site_passes_every_check():
    transport = FakeTransport(_healthy_pages())
    results = smoke.check_site(_public_site(), {"max_latency_ms": 3000, "tls_min_days_remaining": 14}, transport)
    failed = [row for row in results if row["result"] == "FAIL"]
    assert failed == []
    by_check = _results_by_check(results)
    assert by_check["TLS validity"]["result"] == "PASS"
    assert by_check["GET / status"]["result"] == "PASS"
    assert by_check["GET / latency"]["result"] == "PASS"
    assert by_check["www -> apex 301"]["result"] == "PASS"
    assert by_check["GET / x-robots-tag"]["result"] == "PASS"
    assert by_check["robots.txt validity"]["result"] == "PASS"
    assert "2 URL(s)" in by_check["sitemap.xml validity"]["detail"]
    assert all(call[0] != "POST" for call in transport.calls)


def test_latency_over_threshold_fails():
    pages = _healthy_pages()
    pages["https://acme-studio.example/"]["latency_ms"] = 4500.0
    results = smoke.check_site(_public_site(), {"max_latency_ms": 3000}, FakeTransport(pages))
    row = _results_by_check(results)["GET / latency"]
    assert row["result"] == "FAIL"
    assert "4500 ms" in row["detail"]


def test_tls_below_min_days_fails():
    transport = FakeTransport(
        _healthy_pages(),
        tls={"ok": False, "detail": "certificate expires in 3 days (min 14).", "days_remaining": 3},
    )
    results = smoke.check_site(_public_site(), {"tls_min_days_remaining": 14}, transport)
    assert _results_by_check(results)["TLS validity"]["result"] == "FAIL"


def test_www_redirect_must_be_301_to_apex():
    pages = _healthy_pages()
    pages["https://www.acme-studio.example/"] = {
        "status": 302,
        "headers": {"location": "https://acme-studio.example/"},
        "body": b"",
        "latency_ms": 20.0,
    }
    results = smoke.check_site(_public_site(), {}, FakeTransport(pages))
    assert _results_by_check(results)["www -> apex 301"]["result"] == "FAIL"


def test_public_site_fails_on_proxy_noindex_header():
    pages = _healthy_pages()
    pages["https://acme-studio.example/"]["headers"]["x-robots-tag"] = "noindex, nofollow"
    results = smoke.check_site(_public_site(), {}, FakeTransport(pages))
    row = _results_by_check(results)["GET / x-robots-tag"]
    assert row["result"] == "FAIL"
    assert "noindex" in row["detail"]


def test_private_site_requires_noindex():
    site = {
        "name": "northstar-ops",
        "base_url": "https://northstar-ops.example",
        "visibility": "private",
        "check_www_redirect": False,
        "routes": [{"path": "/", "expect_status": 200}],
        "robots": {"required": False},
        "sitemap": {"required": False},
    }
    pages = {
        "https://northstar-ops.example/": {
            "status": 200,
            "headers": {"content-type": "text/html", "x-robots-tag": "noindex"},
            "body": HTML_NOINDEX,
            "latency_ms": 40.0,
        },
        "https://northstar-ops.example/robots.txt": {
            "status": 404,
            "headers": {"content-type": "text/plain"},
            "body": b"",
            "latency_ms": 10.0,
        },
        "https://northstar-ops.example/sitemap.xml": {
            "status": 404,
            "headers": {"content-type": "text/plain"},
            "body": b"",
            "latency_ms": 10.0,
        },
    }
    results = smoke.check_site(site, {}, FakeTransport(pages, tls={"ok": True, "detail": "ok"}))
    by_check = _results_by_check(results)
    assert by_check["GET / x-robots-tag"]["result"] == "PASS"
    assert by_check["robots.txt validity"]["result"] == "SKIP"
    assert by_check["sitemap.xml validity"]["result"] == "SKIP"


def test_robots_html_is_invalid():
    ok, detail = smoke.validate_robots(b"<!doctype html><html></html>", {"content-type": "text/html"})
    assert ok is False
    assert "HTML" in detail


def test_sitemap_rejects_foreign_host_and_counts_urls():
    foreign = b"""<?xml version="1.0"?><urlset>
      <url><loc>https://other.example/</loc></url>
    </urlset>"""
    ok, detail = smoke.validate_sitemap(foreign, {"content-type": "application/xml"}, "acme-studio.example")
    assert ok is False
    assert "another host" in detail
    ok, detail = smoke.validate_sitemap(SITEMAP_OK, {"content-type": "application/xml"}, "acme-studio.example")
    assert ok is True
    assert "2 URL(s)" in detail


def test_run_checks_json_summary_and_unknown_site():
    config = {"defaults": {}, "sites": [_public_site()]}
    report = smoke.run_checks(config, transport=FakeTransport(_healthy_pages()))
    assert report["fails"] == 0
    assert report["passes"] >= 6
    try:
        smoke.run_checks(config, site_names=["missing-site"], transport=FakeTransport(_healthy_pages()))
        raise AssertionError("expected KeyError")
    except KeyError as exc:
        assert "missing-site" in str(exc)


def test_cli_json_and_nonzero_exit(tmp_path, capsys):
    config_path = tmp_path / "sites.json"
    config_path.write_text(json.dumps({"defaults": {}, "sites": [_public_site()]}), encoding="utf-8")
    report_path = tmp_path / "report.json"

    class Boom(smoke.LiveTransport):
        def fetch(self, url, method="GET", timeout=20.0):
            return {
                "url": url,
                "method": method,
                "status": 500,
                "headers": {"content-type": "text/plain"},
                "body": b"nope",
                "latency_ms": 10.0,
                "error": None,
            }

        def tls_check(self, host, min_days):
            return {"ok": False, "detail": "TLS failed: fixture"}

    original = smoke.LiveTransport
    smoke.LiveTransport = Boom
    try:
        code = smoke.main(["--config", str(config_path), "--json", "--report", str(report_path)])
    finally:
        smoke.LiveTransport = original
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 1
    assert payload["fails"] >= 1
    written = json.loads(report_path.read_text(encoding="utf-8"))
    assert written["fails"] == payload["fails"]


def test_cli_table_output_on_success(tmp_path, capsys, monkeypatch):
    config_path = tmp_path / "sites.json"
    config_path.write_text(json.dumps({"defaults": {}, "sites": [_public_site()]}), encoding="utf-8")
    transport = FakeTransport(_healthy_pages())

    class FixtureTransport(smoke.LiveTransport):
        def fetch(self, url, method="GET", timeout=20.0):
            return transport.fetch(url, method=method, timeout=timeout)

        def tls_check(self, host, min_days):
            return transport.tls_check(host, min_days)

    monkeypatch.setattr(smoke, "LiveTransport", FixtureTransport)
    code = smoke.main(["--config", str(config_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "Site" in captured.out and "Check" in captured.out and "Result" in captured.out
    assert "PASS" in captured.out
    assert "passed" in captured.out
    assert "failed" in captured.out
