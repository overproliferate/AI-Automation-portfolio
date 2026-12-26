[![CI](https://github.com/overproliferate/AI-Automation-portfolio/actions/workflows/ci.yml/badge.svg)](https://github.com/overproliferate/AI-Automation-portfolio/actions/workflows/ci.yml)

# Justin Lujan: AI agent and automation portfolio

I design and direct AI-agent systems and automation tools, and build them with AI coding agents (the code here was written by AI coding agents working to my specifications). This repo collects working Python tooling from that work: client-facing automation demos, a retrieval-backed decision system, MCP servers, paper-trading research bots, a video automation pipeline, a document Q&A app, and the operations tooling that keeps a fleet of agents running on one machine.

Everything in this repository is sanitized for public release: no credentials, no personal data, and no real rules, trade logs, prospect lists, or results. Sample data is synthetic and labelled as such. The video demo is a preview of an AI-generated 9:16 UGC ad.

## What I Automate for Clients

- **Lead gen and outreach pipelines.** Ingest prospects, score fit, dedupe across runs, keep each brand on its own mailbox, and stop at a draft unless a human approves send.
- **Content and video automation.** Cut long recordings into captioned short clips, with timing checks and QA gates before anything is published.
- **Custom MCP integrations.** Give agents a narrow, read-only or local tool surface (market data, decision checks, document Q&A) instead of a pile of ad-hoc scripts.
- **Multi-agent governance.** Route work to the right specialist, keep brands isolated, and require human approval before spending, external messages, or DNS/account changes.
- **Live site QA and monitoring.** After a deploy, check HTTP status, latency, TLS expiry, `www` redirects, accidental `noindex` headers, `robots.txt`, and sitemaps.

## Live Deployed Work

These are live production sites, separate from the sanitized demos in this repo:

- [https://offcamerastudio.org](https://offcamerastudio.org) — live production deployment with Cloudflare Worker reverse-proxy routing, TLS, and automated smoke-test verification.
- [https://buyerside.shop](https://buyerside.shop) — live production deployment with Cloudflare Worker reverse-proxy routing, TLS, and automated smoke-test verification.

The checker pattern used for that verification is published here as [`site-smoke-tester/`](site-smoke-tester/), with fictional example hosts only.

## How the portfolio systems fit together

```mermaid
flowchart LR
    Prospects[Prospect lists] --> Leads[lead-outreach-pipeline]
    Leads -->|drafts| Human[Human approval]
    Human --> Outreach[Brand mailbox]
    Tasks[Incoming work] --> Org[multi-agent-org-blueprint]
    Org --> Specialists[Brand-scoped specialists]
    Specialists --> Human
    Sites[Live sites] --> Smoke[site-smoke-tester]
    Smoke --> QA[Deploy / SEO report]
    Clock[Signed webhook] --> Time[webhook-timeclock]
    Time --> Calendar[Dry-run calendar pairing]
    Docs[Documents] --> QAApp[doc-qa-app]
    Rules[Rules and decisions] --> Brain[second-brain]
    Video[Long recordings] --> Clips[video-clip-pipeline]
    Agents[Agent fleet] --> Ops[agent-ops-tooling]
    Brain --> Agents
    Org --> Agents
```

## Projects

| Project | One line |
|---|---|
| [`site-smoke-tester/`](site-smoke-tester/) | Read-only CLI that checks HTTP status, latency, TLS expiry, `www` → apex redirects, `X-Robots-Tag` `noindex`, `robots.txt`, and `sitemap.xml`, with a table plus JSON report. |
| [`multi-agent-org-blueprint/`](multi-agent-org-blueprint/) | Role-card validator, task router, and policy checker for brand-isolated specialist agents and human approval gates. |
| [`lead-outreach-pipeline/`](lead-outreach-pipeline/) | Config-driven prospect scoring, cross-run dedupe, brand isolation, per-brand daily caps, and draft-first outreach. |
| [`webhook-timeclock/`](webhook-timeclock/) | HMAC-signed webhook timeclock with atomic session state, duration rollups, and a dry-run calendar-block sync. |
| [`second-brain/`](second-brain/) | FastAPI + SQLite FTS5 service and MCP server that lets agents check rules and past decisions before acting (`decide_check`), shipped with a fictional example dataset. |
| [`polymarket-mcp/`](polymarket-mcp/) | Read-only MCP server for public Polymarket US market data, plus a pretend-money paper ledger it can mark to market. |
| [`paper-trading-bots/`](paper-trading-bots/) | Two paper-only research bots: a Polymarket BTC "both sides" order-book logger and an asyncio Solana meme-coin simulator with versioned rule sets (R22/R23). |
| [`video-clip-pipeline/`](video-clip-pipeline/) | Python/ffmpeg pipeline that cuts long videos into captioned 9:16 clips on silence boundaries verified with Whisper word timings, with automated QA. |
| [`agent-ops-tooling/`](agent-ops-tooling/) | Job queue/guard for heavy jobs, ffmpeg concurrency cap, load watchdog, shared status-file convention with a scrubbing reporter, and a prompt/schedule brief linter. |
| [`doc-qa-app/`](doc-qa-app/) | FastAPI app that answers questions from uploaded .txt, .md, and .pdf files and cites the source chunks. An OpenAI-compatible model is optional; with no API key it answers from a local BM25 index. |

## Demo

The Second Brain and Document Q&A screenshots use the fictional example data shipped in the repo. The clip is a preview of a real AI-generated 9:16 UGC video ad produced with the video pipeline.

![Second Brain dashboard with the example seed data](docs/media/second-brain-dashboard.png)

![Document Q&A answering a sample question in offline mode](docs/media/doc-qa-app.png)

![Preview of a real AI-generated 9:16 UGC video ad from the video pipeline](docs/media/video-clip-pipeline.gif)

## Tech stack
- **Languages:** Python (asyncio, standard library heavy), Bash, a little HTML/JS
- **Web/API:** FastAPI, uvicorn, httpx, websockets
- **Data:** SQLite (FTS5, BM25), JSON/JSONL file-based state
- **AI tooling:** Model Context Protocol (MCP) servers (FastMCP), faster-whisper (ASR and word timings), LLM-agent coordination through shared files
- **Media:** ffmpeg/ffprobe, Pillow, numpy
- **Ops:** flock/nice/taskset job queueing, atomic file writes, QA gates and guard rails

## Honest notes
- These systems were designed and directed by me and built with AI coding agents. I can walk through the design, the trade-offs and the code, but I did not hand-type every line.
- The paper-trading bots are research tools that use pretend money. No profitability is claimed and no results are published.
- The code in this repository is sanitized demo and working tooling. The live production sites are [offcamerastudio.org](https://offcamerastudio.org) and [buyerside.shop](https://buyerside.shop); they are deployed separately from these public examples.

## License
MIT. See [LICENSE](LICENSE).
