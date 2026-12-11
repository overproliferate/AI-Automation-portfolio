# Crypto paper desk (simulator)

`sim.py` is a **paper-only** simulator for newly migrated Solana meme coins. It subscribes to public data feeds, runs a scanner and analyst layers,
sizes and "fills" simulated trades with fees and slippage, applies exit rules, and writes events, trades and a summary per run.
It has no wallet, no keys, no account and sends nothing on-chain. If a data source can't be fetched, the run says so; prices are never invented.

## Stack
Python 3.9+, `asyncio`, `httpx`, `websockets`. Public, key-free sources: PumpPortal websocket, DexScreener tokens API, RugCheck public reports, public Solana RPC.

## Rule sets
- **R22** (in `sim.py`): wait for a 15% dip on a newly migrated coin, then buy after a bounce confirmation; 25% stop, half off at 2x, 40% trail, dead-money exit after 3 h.
- **R23** (`sim_r23.py`, default): a scored-rubric entry, fixed small ticket, hard vetoes (dev holdings, bundles/insiders, LP lock, delegations, liquidity), -30% stop, scale-out at 2x/4x, trailing exit, time stop, daily/weekly loss limits and a cooldown after repeated losses. All thresholds are in the `R23` dict at the top of `sim_r23.py`; each closed trade is tagged with the rules version.
- Honest-measurement choices: 1% slippage against every simulated fill, fee model applied each way, "no data" counts as a failed check.

## Run
```bash
pip install httpx websockets
python sim.py --minutes 120 --rules R23      # writes runs/<timestamp>/{events,paper_trades,prices}.jsonl and summary.json
python replay.py runs/<run>                  # replay entry/exit parameters against the recorded price ticks
```
Optional: `PAPER_RPC_URL` to use a different Solana RPC endpoint (treat a paid RPC URL as a secret; keep it in your environment, never in git).

## Files
`sim.py`, `sim_r23.py`, `replay.py`, `be_replay.py` (breakeven-stop what-if), `sample_run/` (synthetic example output format only).

## Architecture note
`Sim` (in `sim.py`) owns the websocket, HTTP clients, per-coin state machine (scanner -> analyst checks -> score -> waiting -> open -> closed), risk loop and writers.
`SimR23` subclasses it and overrides the checks, scoring and exits; `sim.py --rules R23` imports it. Runs carry state in small JSON files so a restart does not lose context.
Paper results are not a profit claim and do not predict live results.
