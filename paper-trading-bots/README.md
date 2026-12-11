# Paper-trading bots

Two **paper-only** research bots. Neither places orders, holds a wallet or uses an exchange account; both read public data only
and write down the trades they *would* have made, so rules can be tested honestly before any real money is considered.

- [`both-sides-btc-logger/`](both-sides-btc-logger/): polls Polymarket BTC Up/Down books and simulates a "buy both sides if the asks sum to under $1 after fees" idea.
- [`crypto-paper-desk/`](crypto-paper-desk/): an asyncio simulator that scans newly migrated Solana meme coins from public data, applies a rule set (R22 dip-buy or R23 playbook), and logs simulated entries and exits with fees and slippage.

**No results are published here.** Real run logs and P&L are deliberately left out; `sample_*` files are synthetic and marked as such.
