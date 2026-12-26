#!/usr/bin/env python3
"""Read-only production smoke test and SEO monitor.

Checks, per site in a JSON config:
  - HTTP status and latency on the root and configured routes
  - TLS certificate validity and days until expiry
  - www -> apex 301 redirect
  - X-Robots-Tag / meta robots noindex (including headers added by a reverse proxy)
  - robots.txt validity
  - sitemap.xml URL count and validity

GET/HEAD/OPTIONS only. Never submits forms. Standard library only.

Usage:
  python3 smoke_test.py
  python3 smoke_test.py --config sites.example.json --json
  python3 smoke_test.py --site acme-studio --report /tmp/smoke-report.json
"""

from __future__ import annotations

import argparse
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
UA = "portfolio-smoke-test/1.0 (+read-only post-deploy check)"
ALLOWED_METHODS = {"GET", "HEAD", "OPTIONS"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url: str, method: str = "GET", timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA})
    opener = urllib.request.build_opener(NoRedirect)
    started = time.perf_counter()
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(2_000_000)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            status = resp.status
            err = None
    except urllib.error.HTTPError as e:
        body = e.read(2_000_000) if e.fp else b""
        headers = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
        status = e.code
        err = None
    except Exception as e:
        elapsed_ms = (time.perf_counter() - started) * 1000
        return {
            "url": url,
            "method": method,
            "status": None,
            "headers": {},
            "body": b"",
            "latency_ms": round(elapsed_ms, 1),
            "error": f"{type(e).__name__}: {e}",
        }
    elapsed_ms = (time.perf_counter() - started) * 1000
    return {
        "url": url,
        "method": method,
        "status": status,
        "headers": headers,
        "body": body,
        "latency_ms": round(elapsed_ms, 1),
        "error": err,
    }


def tls_check(host: str, min_days: int) -> dict:
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, 443), timeout=15) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                cert = ssock.getpeercert()
                proto = ssock.version()
    except Exception as e:
        return {"ok": False, "detail": f"TLS failed: {type(e).__name__}: {e}"}

    not_after = cert.get("notAfter")
    expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
    days = (expires - datetime.now(timezone.utc)).total_seconds() / 86400
    sans = [v for (k, v) in cert.get("subjectAltName", ()) if k == "DNS"]
    issuer = ", ".join("=".join(x) for rdn in cert.get("issuer", ()) for x in rdn)
    ok = days >= min_days
    detail = (
        f"{proto}; expires {expires.date().isoformat()} ({days:.0f} days left); "
        f"issuer {issuer}; SAN {', '.join(sans) if sans else 'none'}"
    )
    if not ok:
        detail = f"certificate expires in {days:.0f} days (min {min_days}). " + detail
    return {"ok": ok, "detail": detail, "days_remaining": round(days, 1)}


class LiveTransport:
    """Default network transport. Tests inject a fake instead."""

    def fetch(self, url: str, method: str = "GET", timeout: float = 20.0) -> dict:
        return fetch(url, method=method, timeout=timeout)

    def tls_check(self, host: str, min_days: int) -> dict:
        return tls_check(host, min_days)


def robots_header(headers: dict) -> str:
    return (headers.get("x-robots-tag") or "").strip()


def meta_noindex(body: bytes) -> bool:
    text = body.decode("utf-8", "replace").lower()
    idx = 0
    while True:
        start = text.find("<meta", idx)
        if start < 0:
            return False
        end = text.find(">", start)
        if end < 0:
            return False
        tag = text[start:end]
        if "robots" in tag and "noindex" in tag:
            return True
        idx = end + 1


def validate_robots(body: bytes, headers: dict) -> tuple[bool, str]:
    ctype = (headers.get("content-type") or "").lower()
    text = body.decode("utf-8", "replace")
    stripped = text.lstrip().lower()
    if "html" in ctype or stripped.startswith("<!doctype") or stripped.startswith("<html"):
        return False, "robots.txt returned HTML, not a robots file"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return False, "robots.txt is empty"
    has_ua = any(ln.lower().startswith("user-agent:") for ln in lines)
    if not has_ua:
        return False, "robots.txt has no User-agent line"
    sitemap_lines = [ln for ln in lines if ln.lower().startswith("sitemap:")]
    detail = "valid robots.txt (" + "; ".join(lines[:6]) + ")"
    if sitemap_lines:
        detail += f"; {len(sitemap_lines)} Sitemap line(s)"
    return True, detail


def validate_sitemap(body: bytes, headers: dict, host: str) -> tuple[bool, str]:
    ctype = (headers.get("content-type") or "").lower()
    text = body.decode("utf-8", "replace").lstrip()
    if "html" in ctype or text.lower().startswith("<!doctype") or text.lower().startswith("<html"):
        return False, "sitemap.xml returned HTML, not XML"
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        return False, f"sitemap.xml is not well-formed XML: {e}"
    tag = root.tag.split("}")[-1]
    if tag not in {"urlset", "sitemapindex"}:
        return False, f"sitemap root is <{tag}>, expected urlset or sitemapindex"
    locs = [el.text.strip() for el in root.iter() if el.tag.split("}")[-1] == "loc" and el.text]
    if not locs:
        return False, "sitemap has no <loc> entries"
    apex = host.removeprefix("www.")
    bad = []
    for url in locs:
        parsed_host = urlparse(url).hostname
        if parsed_host and parsed_host.removeprefix("www.") != apex:
            bad.append(url)
    if bad:
        return False, f"sitemap lists URLs on another host: {bad[:3]}"
    return True, f"valid {tag} with {len(locs)} URL(s)"


def add(results: list, site: str, check: str, status: str, detail: str, latency_ms=None):
    row = {"site": site, "check": check, "result": status, "detail": detail}
    if latency_ms is not None:
        row["latency_ms"] = latency_ms
    results.append(row)


def _header_map(headers: dict) -> dict:
    return {str(k).lower(): v for k, v in (headers or {}).items()}


def check_site(site: dict, defaults: dict, transport=None) -> list:
    transport = transport or LiveTransport()
    results = []
    name = site["name"]
    base = site["base_url"].rstrip("/")
    host = urlparse(base).hostname
    timeout = float(site.get("timeout_seconds", defaults.get("timeout_seconds", 20)))
    max_latency = float(site.get("max_latency_ms", defaults.get("max_latency_ms", 3000)))
    min_days = int(site.get("tls_min_days_remaining", defaults.get("tls_min_days_remaining", 14)))
    visibility = site.get("visibility", "public")
    expect_noindex = visibility == "private"

    tls = transport.tls_check(host, min_days)
    add(results, name, "TLS validity", "PASS" if tls["ok"] else "FAIL", tls["detail"])

    routes = site.get("routes") or [{"path": "/", "expect_status": 200}]
    for route in routes:
        path = route["path"]
        method = route.get("method", "GET").upper()
        if method not in ALLOWED_METHODS:
            add(results, name, f"{method} {path}", "FAIL", "refusing non-read method; smoke test only uses GET/HEAD/OPTIONS")
            continue
        expect = int(route.get("expect_status", 200))
        url = base + path
        resp = transport.fetch(url, method=method, timeout=timeout)
        resp["headers"] = _header_map(resp.get("headers") or {})
        label = f"{method} {path} status"
        if resp.get("error"):
            add(results, name, label, "FAIL", resp["error"], resp.get("latency_ms"))
            continue
        ok = resp["status"] == expect
        detail = f"HTTP {resp['status']} (expected {expect})"
        if route.get("note"):
            detail += f"; {route['note']}"
        add(results, name, label, "PASS" if ok else "FAIL", detail, resp.get("latency_ms"))

        latency_ms = float(resp.get("latency_ms") or 0)
        lat_ok = latency_ms <= max_latency
        add(
            results,
            name,
            f"{method} {path} latency",
            "PASS" if lat_ok else "FAIL",
            f"{latency_ms:.0f} ms (limit {max_latency:.0f} ms)",
            latency_ms,
        )

        if method == "GET" and resp["status"] == 200 and "text/html" in (resp["headers"].get("content-type") or "").lower():
            xr = robots_header(resp["headers"])
            body = resp.get("body") or b""
            has_noindex = "noindex" in xr.lower() or meta_noindex(body)
            if expect_noindex:
                ok_idx = has_noindex
                detail_idx = f"private site: x-robots-tag={xr or '(absent)'}"
                if meta_noindex(body):
                    detail_idx += "; meta robots noindex"
                if not ok_idx:
                    detail_idx = "private site is missing noindex. " + detail_idx
            else:
                ok_idx = not has_noindex
                bits = [f"x-robots-tag={xr or '(absent)'}"]
                if meta_noindex(body):
                    bits.append("meta robots noindex present")
                detail_idx = "public site: " + "; ".join(bits)
                if not ok_idx:
                    detail_idx += " — noindex should be absent on a public site"
            add(results, name, f"GET {path} x-robots-tag", "PASS" if ok_idx else "FAIL", detail_idx)

    if site.get("check_www_redirect"):
        www_url = f"https://www.{host}/"
        resp = transport.fetch(www_url, timeout=timeout)
        resp["headers"] = _header_map(resp.get("headers") or {})
        loc = resp["headers"].get("location", "")
        expected_loc = base + "/"
        ok = resp.get("status") == 301 and loc.rstrip("/") == expected_loc.rstrip("/")
        if resp.get("error"):
            add(results, name, "www -> apex 301", "FAIL", resp["error"], resp.get("latency_ms"))
        else:
            add(
                results,
                name,
                "www -> apex 301",
                "PASS" if ok else "FAIL",
                f"HTTP {resp.get('status')} Location: {loc or '(none)'} (expected 301 -> {expected_loc})",
                resp.get("latency_ms"),
            )

    for kind in ("robots", "sitemap"):
        cfg = site.get(kind) or {}
        path = cfg.get("path", "/robots.txt" if kind == "robots" else "/sitemap.xml")
        required = bool(cfg.get("required", True))
        resp = transport.fetch(base + path, timeout=timeout)
        resp["headers"] = _header_map(resp.get("headers") or {})
        label = "robots.txt validity" if kind == "robots" else "sitemap.xml validity"
        if resp.get("error"):
            add(results, name, label, "FAIL", resp["error"], resp.get("latency_ms"))
            continue
        if resp.get("status") != 200:
            status = "FAIL" if required else "SKIP"
            add(results, name, label, status, f"HTTP {resp.get('status')} for {path}", resp.get("latency_ms"))
            continue
        if kind == "robots":
            ok, detail = validate_robots(resp.get("body") or b"", resp["headers"])
        else:
            ok, detail = validate_sitemap(resp.get("body") or b"", resp["headers"], host)
        if not ok and not required:
            add(results, name, label, "SKIP", detail, resp.get("latency_ms"))
        else:
            add(results, name, label, "PASS" if ok else "FAIL", f"HTTP {resp.get('status')}; {detail}", resp.get("latency_ms"))

    return results


def render_table(results: list) -> str:
    headers = ["Site", "Check", "Result", "Detail"]
    rows = [[r["site"], r["check"], r["result"], r["detail"]] for r in results]
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))

    def fmt(row):
        return " | ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row))

    lines = [fmt(headers), "-+-".join("-" * w for w in widths)]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


def summarize(results: list) -> dict:
    fails = sum(1 for r in results if r["result"] == "FAIL")
    skips = sum(1 for r in results if r["result"] == "SKIP")
    passes = sum(1 for r in results if r["result"] == "PASS")
    return {"passes": passes, "fails": fails, "skips": skips, "results": results}


def run_checks(config: dict, site_names: list[str] | None = None, transport=None) -> dict:
    defaults = config.get("defaults", {})
    sites = list(config["sites"])
    if site_names:
        wanted = set(site_names)
        sites = [s for s in sites if s["name"] in wanted]
        missing = wanted - {s["name"] for s in sites}
        if missing:
            raise KeyError("Unknown site(s): " + ", ".join(sorted(missing)))
    results = []
    for site in sites:
        results.extend(check_site(site, defaults, transport=transport))
    return summarize(results)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only production smoke test and SEO monitor")
    parser.add_argument("--config", default=str(HERE / "sites.example.json"))
    parser.add_argument("--site", action="append", help="Limit to one or more site names")
    parser.add_argument("--json", action="store_true", help="Print the JSON report instead of a table")
    parser.add_argument("--report", help="Write the JSON report to this path")
    args = parser.parse_args(argv)

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    try:
        report = run_checks(config, site_names=args.site)
    except KeyError as e:
        print(str(e).strip("'"), file=sys.stderr)
        return 2

    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_table(report["results"]))
        print()
        print(f"{report['passes']} passed, {report['fails']} failed, {report['skips']} skipped")
        if args.report:
            print(f"JSON report: {args.report}")
    return 1 if report["fails"] else 0


if __name__ == "__main__":
    sys.exit(main())
