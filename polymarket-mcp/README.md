# Polymarket US read-only MCP server + paper ledger

A local **stdio MCP server** that gives an AI agent read-only access to public Polymarket US market data, plus a tiny **paper-trading ledger**
(pretend money only) that the server can read and mark to market.

## Stack
Python 3.10+, `mcp` (FastMCP), `httpx`. Public, unauthenticated endpoints only: the Polymarket US gateway (`gateway.polymarket.us`) and the public Gamma API.
**No API keys, no wallet, no orders.** Only HTTP GET is used; `test_client.py` asserts that no tool name looks like a trading, wallet or deposit action.

## Tools
| Tool | What it does |
|---|---|
| `search_markets(query, limit, include_closed)` | Full-text search of events and markets |
| `get_market(slug_or_id)` / `get_event(slug_or_id)` | One market or event with sides, prices and rules |
| `list_markets(category, kind, order_by, limit, offset)` | Active events/markets, trending by volume, closing soon or newest |
| `get_prices(slug_or_id)` | Yes/No price, best bid/ask (implied No side), last trade, volume, open interest |
| `get_order_book(slug, depth)` | Bid/offer levels and day stats |
| `price_history(slug, interval, max_points)` | Down-sampled price history (1H ... ALL) |
| `paper_ledger(mark_to_market)` | Paper cash, open/settled positions, realized and unrealized P&L (read-only) |

## Architecture note
`server.py` wraps each endpoint in a small function with input validation, result caps (max 50 items, 500 history points, truncated descriptions),
a 15 s timeout and uniform error objects. Polymarket US returns `outcomes`/`outcomePrices` that are not index-aligned, so prices are taken from `marketSides`.
The US order book is the Yes book; No prices are implied as 1 - Yes.
`paper_ledger/paper.py` is a CLI that appends open/settle events to `ledger.jsonl` and keeps `account.json` cash in step; the MCP tool only reads those files.

## Run
```bash
uv run server.py                              # or: pip install "mcp>=1.2,<2" httpx && python server.py
uv run python test_client.py                  # spawns the server over stdio and calls every tool against live public data

# paper ledger (pretend money)
python paper_ledger/paper.py init --cash 100
python paper_ledger/paper.py open --market "Will X happen?" --side yes --price 0.5 --stake 10
python paper_ledger/paper.py status
python paper_ledger/paper.py settle --id PM-001 --outcome yes
```
Ledger files live in `paper_ledger/data/` (git-ignored) or `PM_PAPER_DIR`. `paper_ledger/data/*.example.*` are synthetic examples.

## Limits
Public rate limit is about 20 requests/second/IP. Paper results are not a performance claim and say nothing about live results.
