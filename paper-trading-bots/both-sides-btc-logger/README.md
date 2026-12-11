# Both-sides BTC Up/Down paper logger

**Paper only. No orders, no keys, no wallet.** Only read-only public HTTP calls.

## What it does
Tests a publicly circulated (unverified) idea on Polymarket's BTC Up/Down 5-minute and 15-minute markets:
if best ask(Up) + best ask(Down) + taker fees < $1.00, buying both sides would lock in the gap, because exactly one side settles at $1.
`logger.py` polls the public order books and *simulates* that trade; `summarize.py` reports how often the condition actually held.

- Polls every ~6 s (`BS_INTERVAL`) for the current and next 5m/15m windows, with one batched CLOB `/books` call.
- Per market it writes a snapshot: top asks/bids and sizes for each side, sum of asks, gross gap, net edge after fees, and whether the two books mirror each other.
- A simulated trade needs a net edge >= 1c, uses a flat $10 paper stake split into equal shares, and walks real order-book depth (min 5 shares).
- Two models run side by side: **net** (real taker fee `0.05 * p * (1-p)` per share) and **gross** (0% fees, hypothetical).
- A "one-leg risk" check at the next snapshot (pessimistic, about 6 s later) flags legs that could no longer be bought at the limit.
- After a window ends, the settled outcome is read from the public Gamma API and the paper P&L is recorded.

## Stack
Python 3.9+ standard library only (`urllib`, `json`, `zoneinfo`). Public Polymarket endpoints: Gamma API, CLOB `/books`, Polymarket US gateway.

## Run
```bash
python3 logger.py            # writes data/, summaries/ next to the script (git-ignored)
python3 summarize.py --all   # or --day YYYYMMDD
```
`sample_data/` holds two **synthetic** rows only, to show the snapshot format. No real market logs or results are published here.

## Architecture note
Single-process polling loop -> JSONL snapshots (append-only) -> state file for pending trades -> settle step -> summary generator.
All state is on disk, so the logger can be stopped and restarted without losing pending trades.
