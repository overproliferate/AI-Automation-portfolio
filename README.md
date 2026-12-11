[![CI](https://github.com/overproliferate/AI-Automation-portfolio/actions/workflows/ci.yml/badge.svg)](https://github.com/overproliferate/AI-Automation-portfolio/actions/workflows/ci.yml)

# Justin Lujan: AI agent and automation portfolio

I design and direct AI-agent systems and automation tools, and build them with AI coding agents (the code here was written by AI coding agents working to my specifications). This repo collects working Python tooling from that work: a retrieval-backed decision system, an MCP server, paper-trading research bots, a video automation pipeline, a document Q&A app, and the operations tooling that keeps a fleet of agents running on one machine.

Everything here is sanitized for public release: no credentials, no personal data, and no real rules, trade logs, footage or results. Sample data is synthetic and labelled as such.

## Projects

| Project | One line |
|---|---|
| [`second-brain/`](second-brain/) | FastAPI + SQLite FTS5 service and MCP server that lets agents check rules and past decisions before acting (`decide_check`), shipped with a fictional example dataset. |
| [`polymarket-mcp/`](polymarket-mcp/) | Read-only MCP server for public Polymarket US market data, plus a pretend-money paper ledger it can mark to market. |
| [`paper-trading-bots/`](paper-trading-bots/) | Two paper-only research bots: a Polymarket BTC "both sides" order-book logger and an asyncio Solana meme-coin simulator with versioned rule sets (R22/R23). |
| [`video-clip-pipeline/`](video-clip-pipeline/) | Python/ffmpeg pipeline that cuts long videos into captioned 9:16 clips on silence boundaries verified with Whisper word timings, with automated QA. |
| [`agent-ops-tooling/`](agent-ops-tooling/) | Job queue/guard for heavy jobs, ffmpeg concurrency cap, load watchdog, shared status-file convention with a scrubbing reporter, and a prompt/schedule brief linter. |
| [`doc-qa-app/`](doc-qa-app/) | FastAPI app that answers questions from uploaded .txt, .md, and .pdf files and cites the source chunks. An OpenAI-compatible model is optional; with no API key it answers from a local BM25 index. |

## Demo

These pictures use the fictional example data shipped in the repo. The clip is a scaled preview of the synthetic test-pattern render from `video-clip-pipeline/examples/make_demo_master.sh`, not real footage.

![Second Brain dashboard with the example seed data](docs/media/second-brain-dashboard.png)

![Document Q&A answering a sample question in offline mode](docs/media/doc-qa-app.png)

![Synthetic demo clip from the video pipeline](docs/media/video-clip-pipeline.gif)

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
- This is personal working tooling, not a hosted product. Nothing here has external users.

## License
MIT. See [LICENSE](LICENSE).
