# Site smoke tester: live production QA and SEO monitor

A read-only Python CLI that checks whether a public site is actually healthy after a deploy: HTTP status, latency, TLS expiry, `www` → apex redirects, accidental `noindex` headers (including ones added by a reverse proxy such as a Cloudflare Worker), `robots.txt`, and `sitemap.xml`.

The example config uses fictional hosts (`acme-studio.example`, `northstar-ops.example`). Copy it, point it at the sites you operate, and run the checker. The tool never submits forms and only issues GET, HEAD, or OPTIONS.

Designed and directed by Justin Lujan, built with AI coding agents.

## Why this exists

A site can return HTTP 200 and still be invisible to search, serving an expired certificate, or sending `www` traffic to the wrong host. Reverse proxies can also inject `X-Robots-Tag: noindex` without changing the origin HTML. This checker treats those as first-class failures so a deploy is not "green" until the public surface is actually public.

## Stack

Python standard library only (`urllib`, `ssl`, `xml.etree`). No API keys.

## Run

```bash
cd site-smoke-tester
python3 smoke_test.py --config sites.example.json
python3 smoke_test.py --config sites.example.json --json
python3 smoke_test.py --config sites.example.json --site acme-studio --report /tmp/smoke-report.json
```

The default config path is `sites.example.json`. A live run against those `.example` hosts will fail DNS/TLS, which is expected: they are placeholders. Point `--config` at your own file for a real check.

Exit code `0` means every required check passed. Exit code `1` means at least one check failed. Exit code `2` means the CLI arguments were wrong. That makes the command CI-ready.

## What it checks

| Check | Pass condition |
|---|---|
| HTTP status | Each configured route returns the expected status (default 200). |
| Latency | Each route responds within `max_latency_ms`. |
| TLS | Certificate is valid and has at least `tls_min_days_remaining` days left. |
| `www` → apex | `https://www.<host>/` returns 301 to the apex URL when `check_www_redirect` is true. |
| Indexing | Public sites must not send `X-Robots-Tag: noindex` or a robots meta `noindex`. Private sites must send one of those. |
| `robots.txt` | HTTP 200, not HTML, contains a `User-agent` line. |
| `sitemap.xml` | Well-formed `urlset` or `sitemapindex`, at least one `<loc>`, and every URL stays on the same host. |

## Output

- A readable table on stdout (default).
- A JSON report with `--json`, or written to disk with `--report`.

## Tests

From the repo root:

```bash
pytest tests/test_smoke_test.py
```

Tests inject a fake transport. They do not make live network calls.

## Honest notes

This is sanitized demo tooling. The example hosts are fictional. Live production sites linked from the portfolio README are separate deployments; this folder ships the checker, not those sites' private config.
