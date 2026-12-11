#!/usr/bin/env python3
"""
PAPER-ONLY simulator of a public "dip-buy" meme-coin trading prompt (R22 rules).

Hard limits baked in:
  * No exchange or trading-app account: no login, no API, no referral links.
  * No wallet, no keys, no money, no orders of any kind. Nothing is ever sent on-chain.
  * Public, key-free reads only: PumpPortal free websocket (subscribeMigration/subscribeNewToken),
    DexScreener tokens/v1, RugCheck public report / insiders graph / rugs ticker, public Solana RPC.
  * If a source cannot be fetched, the run says so. Prices are never invented.
"""
import argparse, asyncio, base64, json, math, os, re, sys, time, unicodedata
from collections import defaultdict, deque
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx, websockets

HERE = os.path.dirname(os.path.abspath(__file__))
CARRY_PATH = os.path.join(HERE, "carry-passed.json")
CARRY_COIN_KEYS = ("mint", "creator", "curve", "name", "symbol", "curve_min", "pool", "scan_liq", "analyst_price", "creator_bal_analyst", "creator_bal_mig")
DAILY_PATH = os.path.join(HERE, "daily-pnl.json")
WSOL = "So11111111111111111111111111111111111111112"
CT = ZoneInfo("America/Chicago")
WS_URL = "wss://pumpportal.fun/api/data"
DEX = "https://api.dexscreener.com/tokens/v1/solana/"
RUG = "https://api.rugcheck.xyz/v1"
TOKEN_PROG = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN22_PROG = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

# ---- settings: the prompt's [bracket] defaults ----
S = dict(
    paper_start_cash=100.0,
    min_liq_usd=10000, max_top10_pct=40, max_h1_pct=200, runner_h24_pct=300, min_holders_growth=-0.10,  # Dec 4, 2026 12:51 AM CT: next paper run, owner approved both: top 10 cap 30% -> 40%; holder drop allowance 5% -> 10%. Running run3 keeps the old values in memory.
    min_pool_age_min=10, room_max_min=60,
    dev_max_pct=5, lp_locked_min_pct=99, liq_drop_since_scan_max=50, bundle_max=5, insiders_max_pct=15,
    delegate_max=10,
    alive_vol=25000, organic_buys_txns=150, fast_curve_min=10, max_fresh_pct=50, fresh_top=20, fresh_sigs=10,
    pass_score=50, full_size_score=80,  # Dec 4, 2026 12:33 PM CT: next paper run, owner approved: lower the score cutoff 60 -> 50. A running process keeps the old cutoff in memory. Dip stays 15%, stop stays 25%.
    risk_per_trade_pct=2, stop_pct=25, below_full_pct=50, pool_cap_pct=2, max_ticket_usd=50, min_ticket_usd=1,  # Dec 4 9:30 PM CT tuning: risk 3 -> 2 (size 12% -> 8% of cash), min ticket $2 -> $1 so half-size coins still trade
    max_trades_night=30, night_loss_stop_pct=30,
    dip_wait_min=30, dip_pct=15, crash_pct=20,  # R22 (Dec 8 1:50 AM CT): crash 25 -> 20; R21 (Dec 7 8:40 PM CT): crash 30 -> 25;  # crash 35 -> 30 (Dec 4 9:30 PM CT tuning); now also applies to the deepest dip seen while waiting
    bounce_pct=3, bounce_settle_s=6, bounce_min_dd=8,  # NEW: buy only after price turns up >=3% from the post-dip low, low at least 6 s old, still >=8% under the 10-min high
    live_poll_s=1, live_poll_wait_s=2, shadow_min=30, daily_loss_halt_usd=10.0,  # NEW: live pool price every 1 s (open) / 2 s (waiting); track skipped/closed coins 30 min; halt buys after -$10 realized in a CT day
 high_window_min=10, sell_buy_ratio=1.5,
    recheck_liq_drop=20, recheck_price_up=15,
    tp_mult=2.0, tp_sell_pct=50, trail_pct=40, dead_hours=3, dead_min_gain=5, pulled_drop=80, dev_dump_pct=50,
    no_price_s=60, risk_poll_s=5, scan_poll_s=60,  # DexScreener price only refreshes every ~31 s (measured Dec 4), so 5 s polls never helped; live pool price covers the gap
    fee_pct_above_190=0.45, slippage_pct=1.0,  # Dec 6, 2026 6:20 PM CT (R19): 1% slippage against every paper fill, entry and exit (honest-measurement rule); $0.10 fee each way unchanged
    be_trigger_pct=30,  # R20 (Dec 7, 2026): once price is +30% over entry, move the stop up to entry (breakeven). Replay on all 10 baseline trades: helps HASH and Singularity, changes nothing else
    rules_version="R22",  # every closed paper trade is tagged with this; any rule change must bump it (see changelog.md)
)

def now(): return time.time()
def ts_ct(t=None): return datetime.fromtimestamp(t or now(), CT).strftime("%Y-%m-%d %H:%M:%S CT")
def ts_utc(t=None): return datetime.fromtimestamp(t or now(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))

def fee(usd):
    """Fee schedule of the source prompt (each side). Used for PAPER math only."""
    if usd < 5: return 0.10
    if usd <= 47.50: return round(usd * 0.02, 4)
    if usd <= 190: return 0.95
    return round(usd * S["fee_pct_above_190"] / 100, 4)

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def b58(b):
    n = int.from_bytes(b, "big"); out = ""
    while n: n, r = divmod(n, 58); out = B58[r] + out
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + out

def norm_name(s):
    s = unicodedata.normalize("NFKD", s or "").lower()
    return re.sub(r"[^a-z]", "", s)

class Log:
    def __init__(self, d):
        os.makedirs(d, exist_ok=True); self.d = d
        self.ev = open(os.path.join(d, "events.jsonl"), "a", buffering=1)
        self.tr = open(os.path.join(d, "paper_trades.jsonl"), "a", buffering=1)
    def event(self, bot, kind, **kw):
        rec = dict(ts_ct=ts_ct(), ts_utc=ts_utc(), bot=bot, kind=kind, **kw)
        self.ev.write(json.dumps(rec, default=str) + "\n")
        if kind in ("pass", "audit_pass", "audit_red", "score", "size", "skip", "buy", "sell", "error", "source", "info"):
            print(f"[{rec['ts_ct']}] {bot:8} {kind:10} " + json.dumps(kw, default=str)[:300], flush=True)
    def trade(self, **kw):
        rec = dict(ts_ct=ts_ct(), ts_utc=ts_utc(), mode="PAPER", rules_version=S["rules_version"], **kw)
        self.tr.write(json.dumps(rec, default=str) + "\n")

class Sim:
    def __init__(self, args):
        self.args = args
        self.log = Log(args.out)
        self.http = httpx.AsyncClient(timeout=20, headers={"User-Agent": "paper-sim/1.0"})
        self.rpc_url = args.rpc
        self.rpc_sem = asyncio.Semaphore(3)
        self.created = {}      # mint -> {t, creator, curve, name, symbol}
        self.room = {}         # mint -> coin state (scanner waiting room)
        self.seen_pass = set()
        self.rejected = set()
        self.prices = defaultdict(deque)  # mint -> (t, price)
        self.waiting = {}      # mint -> order waiting for dip
        self.positions = {}    # mint -> open position
        self.closed = []
        self.cash = S["paper_start_cash"]
        self.trades_night = 0
        self.rug_mints, self.rug_creators = set(), set()
        self.runners = {}      # normalized name/symbol -> mint (h24 >= +300% seen today)
        self.stats = defaultdict(int)
        self.sources = defaultdict(lambda: {"ok": 0, "fail": 0, "last_error": None})
        self.stop_at = now() + args.minutes * 60
        self.no_new_buys_at = self.stop_at - args.lock_buffer_min * 60
        self.carry_out = []  # score-passed coins to hand to the next paper run
        self.vaults = {}       # mint -> (base_vault, quote_vault) of the PumpSwap pool, read once from the pool account
        self.vault_fail = {}   # mint -> retry-after time
        self.pair_cache = {}   # mint -> last DexScreener pair
        self.last_dex_t = 0
        self.sol_usd = None
        self.shadow = {}       # mint -> (symbol, until): coins we keep recording after a skip/close, for later replay
        self.live_http = httpx.AsyncClient(timeout=3, headers={"User-Agent": "paper-sim/1.0"})
        self.px = open(os.path.join(args.out, "prices.jsonl"), "a", buffering=1)

    def remember_carry(self, coin, score, liq, reason):
        mint = coin.get("mint")
        if not mint or any(c.get("mint") == mint for c in self.carry_out):
            return
        slim = {k: coin.get(k) for k in CARRY_COIN_KEYS}
        slim["mint"] = mint
        self.carry_out.append(dict(mint=mint, symbol=coin.get("symbol"), score=score, liq=liq, reason=reason, coin=slim))
        self.log.event("brain", "carry", mint=mint, symbol=coin.get("symbol"), score=score, reason=reason)

    def save_carry(self):
        payload = dict(saved_ct=ts_ct(), from_run=os.path.abspath(self.args.out), coins=self.carry_out)
        tmp = CARRY_PATH + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(payload, fh, indent=1, default=str)
        os.replace(tmp, CARRY_PATH)

    async def load_carry(self):
        if not os.path.exists(CARRY_PATH):
            return
        try:
            with open(CARRY_PATH) as fh:
                payload = json.load(fh)
        except Exception as e:
            self.log.event("main", "error", msg="carry file unreadable", error=repr(e)[:200])
            return
        coins = payload.get("coins") or []
        if not coins:
            return
        for item in coins:
            coin = dict(item.get("coin") or {})
            mint = item.get("mint") or coin.get("mint")
            if not mint:
                continue
            coin["mint"] = mint
            coin.setdefault("symbol", item.get("symbol"))
            coin.setdefault("holders_hist", [])
            score = item.get("score")
            liq = item.get("liq")
            if liq is None:
                liq = coin.get("scan_liq") or 0
            self.log.event("brain", "carry_in", mint=mint, symbol=coin.get("symbol"), score=score,
                           reason=item.get("reason"), from_run=payload.get("from_run"))
            await self.brain(coin, score if score is not None else 0, liq or 0)
        # Leave the file in place until this run ends, so a crash does not drop coins
        # that were handed over. The end of this run rewrites it with whatever is still pending.

    # ---------- sources ----------
    def src(self, name, ok, err=None):
        s = self.sources[name]; s["ok" if ok else "fail"] += 1
        if err: s["last_error"] = str(err)[:200]

    async def get_json(self, name, url, retries=3):
        for i in range(retries):
            try:
                r = await self.http.get(url)
                if r.status_code == 429:
                    self.src(name, False, "429"); await asyncio.sleep(30 if name == "dexscreener" else 5); continue
                r.raise_for_status(); self.src(name, True); return r.json()
            except Exception as e:
                self.src(name, False, e); await asyncio.sleep(2)
        return None

    async def rpc(self, method, params, retries=3):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        for i in range(retries):
            try:
                async with self.rpc_sem:
                    r = await self.http.post(self.rpc_url, json=body, timeout=40)
                if r.status_code == 429:
                    self.src("rpc", False, "429"); await asyncio.sleep(3 + 3 * i); continue
                j = r.json()
                if "error" in j:
                    self.src("rpc", False, j["error"]); await asyncio.sleep(2); continue
                self.src("rpc", True); return j["result"]
            except Exception as e:
                self.src("rpc", False, e); await asyncio.sleep(2)
        return None

    # ---------- live pool price (PumpSwap pool vault balances over public RPC; no key) ----------
    async def ensure_vaults(self, mint, pool):
        if mint in self.vaults: return True
        if not pool or now() < self.vault_fail.get(mint, 0): return False
        res = await self.rpc("getAccountInfo", [pool, {"encoding": "base64"}], retries=1)
        try:
            d = base64.b64decode(res["value"]["data"][0])
            # R20 (Dec 7, 2026): any quote token, not only WSOL. Run 30's two trades were in WBTC- and GOOGLx-quoted
            # PumpSwap pools, so they got 0 live ticks and traded on ~31 s stale DexScreener prices.
            if len(d) >= 203 and b58(d[43:75]) == mint:
                self.vaults[mint] = (b58(d[139:171]), b58(d[171:203])); return True
        except Exception: pass
        self.vault_fail[mint] = now() + 30
        return False

    async def live_prices(self, mints, pairs):
        """One getMultipleAccounts call for every watched pool. Returns mint -> USD price, or {} on any failure (caller falls back to DexScreener)."""
        order, accts, qusd = [], [], {}
        for m in mints:
            p = pairs.get(m)
            if not p: continue
            if not await self.ensure_vaults(m, p.get("pairAddress")): continue
            # quote token USD = DexScreener priceUsd / priceNative for this pair (priceNative is in the pair's quote token)
            try:
                if (p.get("baseToken") or {}).get("address") not in (None, m): continue
                if not (p.get("priceNative") and p.get("priceUsd")): continue
                q = float(p["priceUsd"]) / float(p["priceNative"])
                if (p.get("quoteToken") or {}).get("address") == WSOL: self.sol_usd = q
            except Exception: continue
            order.append(m); accts += list(self.vaults[m]); qusd[m] = q
        if not order: return {}
        try:
            r = await self.live_http.post(self.rpc_url, json={"jsonrpc": "2.0", "id": 1, "method": "getMultipleAccounts",
                                                              "params": [accts[:100], {"encoding": "jsonParsed"}]})
            if r.status_code != 200: self.src("rpc_live", False, r.status_code); return {}
            vals = r.json()["result"]["value"]
            out = {}
            for i, m in enumerate(order):
                b, q = vals[2 * i], vals[2 * i + 1]
                if not b or not q: continue
                bt = b["data"]["parsed"]["info"]["tokenAmount"]; qt = q["data"]["parsed"]["info"]["tokenAmount"]
                ba = int(bt["amount"]) / 10 ** bt["decimals"]; qa = int(qt["amount"]) / 10 ** qt["decimals"]
                if ba > 0 and qa > 0: out[m] = (qa / ba) * qusd[m]
            self.src("rpc_live", True)
            return out
        except Exception as e:
            self.src("rpc_live", False, e); return {}

    def day_key(self): return datetime.now(CT).strftime("%Y-%m-%d")

    def day_pnl(self):
        try:
            with open(DAILY_PATH) as fh: return float(json.load(fh).get(self.day_key(), {}).get("realized", 0.0))
        except Exception: return 0.0

    def add_day_pnl(self, x):
        try:
            try:
                with open(DAILY_PATH) as fh: d = json.load(fh)
            except Exception: d = {}
            k = self.day_key(); cur = d.get(k, {"realized": 0.0, "trades": 0})
            cur["realized"] = round(cur.get("realized", 0.0) + x, 4); cur["trades"] = cur.get("trades", 0) + 1
            d[k] = cur
            with open(DAILY_PATH + ".tmp", "w") as fh: json.dump(d, fh, indent=1)
            os.replace(DAILY_PATH + ".tmp", DAILY_PATH)
        except Exception as e:
            self.log.event("main", "error", msg="daily pnl write failed", error=repr(e)[:150])

    async def dex_batch(self, mints):
        out = {}
        mints = list(mints)
        for i in range(0, len(mints), 30):
            chunk = mints[i:i + 30]
            j = await self.get_json("dexscreener", DEX + ",".join(chunk))
            if j is None: continue
            for p in j:
                if p.get("chainId") != "solana": continue
                m = p.get("baseToken", {}).get("address")
                if m not in chunk or p.get("dexId") != "pumpswap": continue
                if m not in out or (p.get("liquidity") or {}).get("usd", 0) > (out[m].get("liquidity") or {}).get("usd", 0):
                    out[m] = p
        return out

    async def token_accounts(self, mint):
        """All token accounts of a mint (Token + Token-2022) via public RPC, parsed from raw bytes.
        Returns list of dicts {owner, amount, delegate} or None if RPC refused."""
        accs, ok_any = [], False
        for prog, filt in ((TOKEN_PROG, [{"dataSize": 165}, {"memcmp": {"offset": 0, "bytes": mint}}]),
                           (TOKEN22_PROG, [{"memcmp": {"offset": 0, "bytes": mint}}])):
            res = await self.rpc("getProgramAccounts", [prog, {"encoding": "base64", "dataSlice": {"offset": 32, "length": 76}, "filters": filt}])
            if res is None: continue
            ok_any = True
            for a in res:
                d = base64.b64decode(a["account"]["data"][0])
                if len(d) < 76: continue
                owner = b58(d[0:32]); amount = int.from_bytes(d[32:40], "little")
                has_del = int.from_bytes(d[40:44], "little") == 1
                accs.append(dict(owner=owner, amount=amount, delegate=b58(d[44:76]) if has_del else None))
        return accs if ok_any else None

    async def creator_balance(self, creator, mint):
        if not creator: return None
        res = await self.rpc("getTokenAccountsByOwner", [creator, {"mint": mint}, {"encoding": "jsonParsed"}])
        if res is None: return None
        return sum(int(a["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]) for a in res["value"])

    async def supply(self, mint):
        res = await self.rpc("getTokenSupply", [mint])
        return int(res["value"]["amount"]) if res else None

    def holders_top10(self, accs, supply, excl):
        by_owner = defaultdict(int)
        for a in accs:
            if a["amount"] > 0: by_owner[a["owner"]] += a["amount"]
        holders = len(by_owner)
        top = sorted((v for o, v in by_owner.items() if o not in excl), reverse=True)[:10]
        top10 = 100 * sum(top) / supply if supply else None
        return holders, top10, by_owner

    def record_price(self, mint, p):
        try: price = float(p.get("priceUsd"))
        except Exception: return None
        q = self.prices[mint]; t = now(); q.append((t, price))
        while q and q[0][0] < t - 3600: q.popleft()
        try:
            self.px.write(json.dumps(dict(t=round(t, 2), ct=ts_ct(t)[11:19], m=mint, s=(p.get("baseToken") or {}).get("symbol"), p=price,
                                          live=bool(p.get("_live")), liq=(p.get("liquidity") or {}).get("usd"),
                                          b5=((p.get("txns") or {}).get("m5") or {}).get("buys"), s5=((p.get("txns") or {}).get("m5") or {}).get("sells"))) + "\n")
        except Exception: pass
        return price

    def high(self, mint, minutes):
        t = now() - minutes * 60
        vals = [p for (tt, p) in self.prices[mint] if tt >= t]
        return max(vals) if vals else None

    # ---------- PumpPortal ----------
    async def ws_loop(self):
        backoff = 1
        while now() < self.stop_at:
            try:
                async with websockets.connect(WS_URL, open_timeout=20, ping_interval=30) as ws:
                    await ws.send(json.dumps({"method": "subscribeMigration"}))
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    self.log.event("scanner", "source", source="pumpportal", status="connected")
                    backoff = 1
                    while now() < self.stop_at:
                        raw = await asyncio.wait_for(ws.recv(), 120)
                        m = json.loads(raw); self.src("pumpportal", True)
                        if "message" in m: continue
                        if m.get("txType") == "create":
                            self.stats["new_tokens_seen"] += 1
                            self.created[m["mint"]] = dict(t=now(), creator=m.get("traderPublicKey"), curve=m.get("bondingCurveKey"),
                                                            name=m.get("name"), symbol=m.get("symbol"))
                        elif m.get("txType") == "migrate":
                            self.stats["migrations_seen"] += 1
                            if now() < self.no_new_buys_at:
                                asyncio.create_task(self.safe(self.register(m["mint"], m), "scanner", m["mint"]))
            except Exception as e:
                self.src("pumpportal", False, e)
                self.log.event("scanner", "source", source="pumpportal", status="reconnect", error=str(e)[:150], backoff=backoff)
                await asyncio.sleep(backoff); backoff = min(60, backoff * 2)

    async def register(self, mint, msg):
        if mint in self.room or mint in self.seen_pass: return
        c = self.created.get(mint, {})
        coin = dict(mint=mint, migrated_at=now(), creator=c.get("creator"), curve=c.get("curve"),
                    name=c.get("name"), symbol=c.get("symbol"), curve_min=None, holders_hist=[],
                    creator_bal_mig=None, pool=None, scan_liq=None)
        if c: coin["curve_min"] = (coin["migrated_at"] - c["t"]) / 60
        if not coin["creator"]:  # 2nd source: RugCheck report
            rep = await self.get_json("rugcheck", f"{RUG}/tokens/{mint}/report")
            if rep:
                coin["creator"] = rep.get("creator"); coin["name"] = (rep.get("tokenMeta") or {}).get("name")
                coin["symbol"] = (rep.get("tokenMeta") or {}).get("symbol")
                da = rep.get("detectedAt")
                # curve_min from detectedAt only if it was before tonight's start (prompt). Not reliable here -> stays null.
        coin["creator_bal_mig"] = await self.creator_balance(coin["creator"], mint)
        self.room[mint] = coin
        self.log.event("scanner", "room", mint=mint, name=coin["name"], symbol=coin["symbol"], creator=coin["creator"],
                       curve_min=coin["curve_min"], creator_bal_mig=coin["creator_bal_mig"])

    # ---------- Scanner ----------
    async def scan_loop(self):
        while now() < self.stop_at:
            t0 = now()
            if self.room:
                pairs = await self.dex_batch(self.room.keys())
                for p in pairs.values():
                    ch = (p.get("priceChange") or {}).get("h24") or 0
                    if ch >= S["runner_h24_pct"]:
                        for k in (norm_name(p["baseToken"].get("name")), norm_name(p["baseToken"].get("symbol"))):
                            if len(k) >= 3: self.runners.setdefault(k, p["baseToken"]["address"])
                for mint, coin in list(self.room.items()):
                    await self.safe(self.scan_one(mint, coin, pairs.get(mint)), "loop", None)
            await asyncio.sleep(max(1, S["scan_poll_s"] - (now() - t0)))

    async def holders_snapshot(self, coin):
        accs = await self.token_accounts(coin["mint"])
        sup = await self.supply(coin["mint"])
        if accs is None or sup is None: return None
        excl = {coin.get("pool"), coin.get("curve")}
        h, top10, _ = self.holders_top10(accs, sup, excl)
        coin["holders_hist"].append((now(), h))
        return h, top10

    def shift_timers(self, gap):
        # R21 (Dec 7, 2026): box pauses no longer eat the room, dip-wait and shadow timers.
        for c in self.room.values():
            if c.get("migrated_at"): c["migrated_at"] += gap
        for o in self.waiting.values():
            o["since"] += gap
        for m, (sym, until) in list(self.shadow.items()):
            self.shadow[m] = (sym, until + gap)

    def check_pause(self):
        t = now(); last = getattr(self, "_tick", None); self._tick = t
        if last is None: return 0
        gap = t - last - 5
        if gap > 30:
            self.paused_s = getattr(self, "paused_s", 0.0) + gap
            self.stop_at += gap; self.no_new_buys_at += gap
            self.stats["box_pauses"] += 1
            self.shift_timers(gap)
            self.log.event("main", "info", msg="box pause detected, end and timers moved later", pause_s=round(gap),
                           paused_total_min=round(self.paused_s / 60, 1), new_end_ct=ts_ct(self.stop_at))
            return gap
        return 0

    def kill(self, mint, coin, reason, **kw):
        self.room.pop(mint, None); self.rejected.add(mint); self.stats["scanner_kills"] += 1
        self.log.event("scanner", "kill", mint=mint, symbol=coin.get("symbol"), reason=reason, **kw)

    async def scan_one(self, mint, coin, p):
        self.check_pause()
        age_room = (now() - coin["migrated_at"]) / 60
        if age_room > S["room_max_min"]:
            liq_at_drop = None
            if p is not None:
                liq_at_drop = (p.get("liquidity") or {}).get("usd")
            self.room.pop(mint, None); self.stats["scanner_drops"] += 1
            self.log.event("scanner", "drop", mint=mint, reason=f"{S['room_max_min']} min without pass",
                           dex_known=p is not None, liquidityUsd=liq_at_drop)
            return
        if p is None: return  # never passes a coin DexScreener doesn't know (yet)
        price = self.record_price(mint, p)
        coin["pool"] = p.get("pairAddress")
        coin["name"] = coin["name"] or p["baseToken"].get("name"); coin["symbol"] = coin["symbol"] or p["baseToken"].get("symbol")
        if (p.get("liquidity") or {}).get("usd") is None:
            return  # DexScreener has the pair but no liquidity figure yet: wait for the next read (it can't pass without one)
        liq = p["liquidity"]["usd"]
        h1 = (p.get("priceChange") or {}).get("h1") or 0
        # Low liquidity is not an instant kill. The coin stays in the waiting room
        # until room_max_min (60 min). The timeout above drops it if liquidity never
        # reaches min_liq_usd. Spike, copycat, and top-10 kills still apply while waiting.
        # scan_liq is the liquidity once the coin first meets the floor, so later
        # "liquidity down" checks are not anchored to an early near-zero reading.
        if liq >= S["min_liq_usd"] and coin["scan_liq"] is None:
            coin["scan_liq"] = liq
        if h1 > S["max_h1_pct"]: return self.kill(mint, coin, f"+{h1:.0f}% in 1h")
        for k in (norm_name(coin["name"]), norm_name(coin["symbol"])):
            for rk, rm in self.runners.items():
                if rm != mint and len(k) >= 3 and (k == rk or k in rk or rk in k):
                    return self.kill(mint, coin, f"copycat of {rk}")
        # holders snapshot every 5 min (source prompt polls every 60s via an exchange API; here public RPC, less often)
        last = coin["holders_hist"][-1][0] if coin["holders_hist"] else 0
        pc = p.get("pairCreatedAt"); pool_age = (now() - pc / 1000) / 60 if pc else age_room
        due_pass = pool_age >= S["min_pool_age_min"]
        snap = None
        if now() - last >= 300 or due_pass:
            snap = await self.holders_snapshot(coin)
            if snap is None and due_pass:
                return self.kill(mint, coin, "no data: holders/top10 (RPC refused)")
            if snap and snap[1] is not None and snap[1] > S["max_top10_pct"]:
                return self.kill(mint, coin, f"top 10 hold {snap[1]:.0f}%")
        if not due_pass: return
        # holders_growth over ~10 min
        hist = coin["holders_hist"]; cur = hist[-1]
        old = [h for (t, h) in hist if t <= cur[0] - 9 * 60]
        if not old: return  # wait until we have a 10-min-old snapshot (prompt needs holders 10 min ago)
        growth = cur[1] / old[-1] - 1 if old[-1] else 0
        if growth < S["min_holders_growth"]:
            return self.kill(mint, coin, f"holders leaving {growth*100:.0f}% in 10m")
        if liq < S["min_liq_usd"]:
            return  # still under the liquidity floor; keep waiting until the 60 min drop
        vol = p.get("volume") or {}
        out = dict(mint=mint, name=coin["name"], symbol=coin["symbol"], pool=coin["pool"], liquidityUsd=liq,
                   top10Pct=snap[1] if snap else None, h1ChangePct=h1, ageMin=round(pool_age, 1),
                   liqMcap=(liq / p["marketCap"]) if p.get("marketCap") else None,
                   accel=(vol.get("m5", 0) * 12 / vol["h1"]) if vol.get("h1") else None, holdersGrowth=round(growth, 3),
                   exchangeWarnings="not checked (no exchange account, by design)")
        self.room.pop(mint, None); self.seen_pass.add(mint); self.stats["scanner_pass"] += 1
        self.log.event("scanner", "pass", **out)
        asyncio.create_task(self.safe(self.analyst(coin, p), "analyst", mint))

    # ---------- Analyst ----------
    async def analyst(self, coin, p0):
        mint = coin["mint"]; layers = []
        def red(n, name, value, source):
            layers.append(dict(n=n, name=name, passed=False, value=value, source=source))
            for k in range(n + 1, 9): layers.append(dict(n=k, name="", passed=None, value="not checked", source=None))
            self.stats["analyst_red"] += 1; self.stats[f"red_layer_{n}"] += 1; self.rejected.add(mint)
            self.log.event("analyst", "audit_red", mint=mint, symbol=coin["symbol"], layer=n, name=name, value=value, layers=layers)
        def ok(n, name, value, source): layers.append(dict(n=n, name=name, passed=True, value=value, source=source))

        info = await self.rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        try: mi = info["value"]["data"]["parsed"]["info"]
        except Exception: mi = None
        if mi is None: return red(1, "Mint authority", "no data: mint", "rpc")
        if mi.get("mintAuthority") is not None: return red(1, "Mint authority", "mint not revoked", "rpc")
        ok(1, "Mint authority", "Revoked", "rpc")
        if mi.get("freezeAuthority") is not None: return red(2, "Freeze authority", "freeze not revoked", "rpc")
        ok(2, "Freeze authority", "Revoked", "rpc")
        supply = int(mi.get("supply", 0)) or await self.supply(mint)

        rep = await self.get_json("rugcheck", f"{RUG}/tokens/{mint}/report")
        creator = coin["creator"] or (rep or {}).get("creator")
        bal_now = await self.creator_balance(creator, mint)
        coin["creator_bal_analyst"] = bal_now
        if creator is None or bal_now is None or supply is None: return red(3, "Dev wallet", "no data: dev", "rpc")
        dev_pct = 100 * bal_now / supply
        if dev_pct >= S["dev_max_pct"]: return red(3, "Dev wallet", f"dev holds {dev_pct:.1f}%", "rpc")
        if coin["creator_bal_mig"] is None: return red(3, "Dev wallet", "no data: dev (balance at migration unknown)", "rpc")
        if bal_now < coin["creator_bal_mig"]: return red(3, "Dev wallet", "dev sold", "rpc")
        ct = (rep or {}).get("creatorTokens") or []
        other = {t.get("mint") if isinstance(t, dict) else t for t in ct if t}
        other |= {m for m, c in self.created.items() if c.get("creator") == creator and m != mint}
        nrug = len(other & self.rug_mints) + (1 if creator in self.rug_creators else 0)
        if nrug: return red(3, "Dev wallet", f"dev rugged {nrug} before", "rugcheck ticker")
        ok(3, "Dev wallet", f"{dev_pct:.1f}% · sold 0", "rpc")

        accs = await self.token_accounts(mint)
        if accs is None: return red(4, "Top 10", "no data: top10", "rpc")
        holders, top10, by_owner = self.holders_top10(accs, supply, {coin.get("pool"), coin.get("curve")})
        if top10 is None or top10 > S["max_top10_pct"]: return red(4, "Top 10", f"top 10 hold {top10:.0f}%" if top10 else "no data", "rpc")  # match scanner: kill only above the cap, so 40% passes
        ok(4, "Top 10", f"{top10:.1f}%", "rpc")

        if rep is None: return red(5, "Liquidity", "no data: liquidity (RugCheck report not fetched)", "rugcheck")
        mk = next((m for m in rep.get("markets") or [] if m.get("pubkey") == coin.get("pool")), None)
        lp = (mk or {}).get("lp") or {}
        if not mk or lp.get("lpLockedPct") is None: return red(5, "Liquidity", "no data: liquidity", "rugcheck")
        fresh = (await self.dex_batch([mint])).get(mint) or p0
        liq_now = (fresh.get("liquidity") or {}).get("usd") or 0
        if lp["lpLockedPct"] < S["lp_locked_min_pct"]: return red(5, "Liquidity", f"liquidity unlocked ({lp['lpLockedPct']:.0f}% locked)", "rugcheck")
        if coin["scan_liq"] and liq_now < coin["scan_liq"] * (1 - S["liq_drop_since_scan_max"] / 100):
            return red(5, "Liquidity", "liquidity down >50% since Scanner", "dexscreener")
        ok(5, "Liquidity", f"{lp['lpLockedPct']:.0f}% burned/locked", "rugcheck")

        pc = fresh.get("pairCreatedAt"); age = (now() - pc / 1000) / 60 if pc else None
        if age is None: return red(6, "Pool age", "no data: pool age", "dexscreener")
        if age < S["min_pool_age_min"]: return red(6, "Pool age", "pool too young", "dexscreener")
        ok(6, "Pool age", f"{age:.0f} min", "dexscreener")

        graph = await self.get_json("rugcheck", f"{RUG}/tokens/{mint}/insiders/graph")
        if not isinstance(graph, list): return red(7, "Bundles", "no data: bundles", "rugcheck")
        if self.args.strict_bundles and len(graph) == 0: return red(7, "Bundles", "no data: bundles (empty graph, strict)", "rugcheck")
        holder_set = set(by_owner)
        parent = {}
        def f(x):
            while parent.setdefault(x, x) != x: parent[x] = parent[parent[x]]; x = parent[x]
            return x
        for net in graph:
            for l in net.get("links") or []:
                a, b = l.get("source"), l.get("target")
                if a in holder_set and b in holder_set: parent[f(a)] = f(b)
        groups = defaultdict(int)
        for x in list(parent): groups[f(x)] += 1
        bundled = max(groups.values()) if groups else 0
        ins = rep.get("insiderNetworks") or []
        ins_pct = 100 * sum((n.get("currentHolding") or 0) for n in ins if isinstance(n, dict)) / supply if supply else 0
        if bundled >= S["bundle_max"]: return red(7, "Bundles", f"{bundled} bundled wallets", "rugcheck")
        if ins_pct >= S["insiders_max_pct"]: return red(7, "Bundles", f"insiders hold {ins_pct:.0f}%", "rugcheck")
        ok(7, "Bundles", f"biggest group {bundled}, insiders {ins_pct:.1f}%" + ("" if ins else ", 0 insider networks (key empty)") +
           ("" if graph else ", graph returned [] (0 networks)"), "rugcheck")

        dels = defaultdict(int)
        for a in accs:
            if a["delegate"]: dels[a["delegate"]] += 1
        worst = max(dels.items(), key=lambda kv: kv[1]) if dels else None
        if worst and worst[1] > S["delegate_max"]: return red(8, "Delegations", f"{worst[1]} wallets -> {worst[0][:4]}...{worst[0][-3:]}", "rpc")
        ok(8, "Delegations", "None" if not worst else f"max {worst[1]}", "rpc")
        self.stats["analyst_8of8"] += 1
        self.log.event("analyst", "audit_pass", mint=mint, symbol=coin["symbol"], layers=layers, holders=holders)

        # ---- SCORE (social off: Plan C, w = 0) ----
        tx = fresh.get("txns") or {}; vol = fresh.get("volume") or {}; pch = fresh.get("priceChange") or {}
        alive = clamp((vol.get("h1") or 0) / S["alive_vol"])
        organic = clamp(((tx.get("h1") or {}).get("buys") or 0) / S["organic_buys_txns"]); notes = ["organic: txns"]
        if ((tx.get("h1") or {}).get("sells") or 0) > ((tx.get("h1") or {}).get("buys") or 0): organic *= 0.5; notes.append("sells>buys")
        if bundled >= 3: organic *= 0.5; notes.append("3+ bundled")
        if coin["curve_min"] is not None and coin["curve_min"] < S["fast_curve_min"]: organic *= 0.5; notes.append(f"fast curve {coin['curve_min']:.1f}m")
        top_owners = [o for o, v in sorted(by_owner.items(), key=lambda kv: -kv[1]) if o not in (coin.get("pool"), coin.get("curve"))][:S["fresh_top"]]
        fresh_n, got = 0, 0
        for o in top_owners:
            sig = await self.rpc("getSignaturesForAddress", [o, {"limit": 20}]); await asyncio.sleep(0.5)
            if sig is None: continue
            got += 1; fresh_n += len(sig) < S["fresh_sigs"]
        fresh_pct = 100 * fresh_n / got if got else None
        if fresh_pct is not None and fresh_pct >= S["max_fresh_pct"]: organic *= 0.5; notes.append(f"fresh {fresh_pct:.0f}%")
        m5 = tx.get("m5") or {}; b5, s5 = m5.get("buys") or 0, m5.get("sells") or 0
        flush = 1.0 if s5 <= b5 else (0.5 if s5 <= S["sell_buy_ratio"] * b5 else 0.0)
        chase = clamp((pch.get("h1") or 0) / 200)
        core = alive + organic + flush + (1 - chase)
        score = round(100 * core / 4)
        passed = score >= S["pass_score"]
        self.stats["scored"] += 1
        self.log.event("analyst", "score", mint=mint, symbol=coin["symbol"], alive=round(alive, 3), organic=round(organic, 3),
                       flush=flush, chase=round(chase, 3), social="off (Plan C)", fresh_pct=fresh_pct, notes=notes, score=score, passed=passed)
        if not passed:
            self.rejected.add(mint); return
        self.stats["score_pass"] += 1
        coin["analyst_price"] = float(fresh.get("priceUsd")) if fresh.get("priceUsd") else None
        coin["creator"] = creator
        await self.brain(coin, score, liq_now)

    # ---------- Brain ----------
    def free_cash(self):
        return self.cash - sum(o["size"] for o in self.waiting.values())

    def equity_loss_pct(self):
        basis = sum(p["cost"] for p in self.positions.values())
        return 100 * (S["paper_start_cash"] - (self.cash + basis)) / S["paper_start_cash"]

    async def brain(self, coin, score, liq):
        mint = coin["mint"]
        def skip(r): self.stats["brain_skip"] += 1; self.log.event("brain", "skip", mint=mint, symbol=coin.get("symbol"), reason=r)
        if now() >= self.no_new_buys_at:
            self.remember_carry(coin, score, liq, "lock time near, no new buys")
            return skip("lock time near, no new buys")
        if self.trades_night >= S["max_trades_night"]: return skip("max trades")
        if self.equity_loss_pct() >= S["night_loss_stop_pct"]: return skip("night loss stop")
        if self.day_pnl() <= -S["daily_loss_halt_usd"]: return skip(f"daily loss halt (day P&L ${self.day_pnl():.2f})")
        if mint in self.positions or mint in self.waiting: return skip("already held/waiting")
        free = self.free_cash()
        raw = free * S["risk_per_trade_pct"] / S["stop_pct"]
        size = raw if score >= S["full_size_score"] else raw * S["below_full_pct"] / 100
        cap = "none"
        if size > liq * S["pool_cap_pct"] / 100: size, cap = liq * S["pool_cap_pct"] / 100, "pool"
        if size > S["max_ticket_usd"]: size, cap = S["max_ticket_usd"], "ticket"
        size = round(size, 2)
        if size < S["min_ticket_usd"]: return skip(f"under $2 (${size})")
        self.log.event("brain", "size", mint=mint, symbol=coin["symbol"], score=score, free_cash=round(free, 2), raw=round(raw, 2),
                       sizeUsd=size, pctOfCash=round(100 * size / free, 1) if free else None, capHit=cap)
        self.waiting[mint] = dict(coin=coin, size=size, score=score, since=now(), scan_liq=coin.get("scan_liq"))
        self.trades_night += 1  # counts orders taken (closest to "trades/night" cap)

    # ---------- Executor + Risk share one 5s DexScreener poll ----------
    async def risk_loop(self):
        while now() < self.stop_at:
            t0 = now()
            for m in [m for m, (_, until) in self.shadow.items() if until < t0]: self.shadow.pop(m, None)
            mints = set(self.waiting) | set(self.positions)
            watch = mints | set(self.shadow)
            if watch:
                if t0 - self.last_dex_t >= S["risk_poll_s"] or (t0 - self.last_dex_t >= 1.5 and any(m not in self.pair_cache for m in watch)):
                    fresh = await self.dex_batch(watch); self.pair_cache.update(fresh); self.last_dex_t = now()
                pairs = {m: self.pair_cache.get(m) for m in watch}
                live = await self.live_prices(watch, {m: p for m, p in pairs.items() if p})
                for m, lp in live.items():
                    p = dict(pairs[m]); p["priceUsd"] = repr(lp); p["_live"] = True; pairs[m] = p
                for mint in list(self.waiting): await self.safe(self.dip_check(mint, pairs.get(mint)), "loop", None)
                for mint in list(self.positions): await self.safe(self.risk_check(mint, pairs.get(mint)), "loop", None)
                for mint in list(self.shadow):
                    if mint not in mints and pairs.get(mint): self.record_price(mint, pairs[mint])
            interval = S["live_poll_s"] if self.positions else (S["live_poll_wait_s"] if (self.waiting or self.shadow) else S["risk_poll_s"])
            await asyncio.sleep(max(0.3, interval - (now() - t0)))
        for mint in list(self.positions):
            self.sell(mint, 100, "lock time (end of run)", self.positions[mint]["last_price"])
        for mint in list(self.waiting):
            o = self.waiting.pop(mint)
            coin = o.get("coin") or {}
            self.remember_carry(coin, o.get("score"), o.get("scan_liq") or coin.get("scan_liq"), "run ended while waiting for dip")
            self.log.event("executor", "skip", mint=mint, symbol=coin.get("symbol"), reason="run ended while waiting for dip; carried to next run")

    async def dip_check(self, mint, p):
        self.check_pause()
        if mint not in self.waiting: return
        o = self.waiting[mint]; coin = o["coin"]
        def skip(r):
            self.waiting.pop(mint, None); self.stats["exec_skip"] += 1
            self.shadow[mint] = (coin.get("symbol"), now() + S["shadow_min"] * 60)
            self.log.event("executor", "skip", mint=mint, symbol=coin["symbol"], reason=r)
        if now() - o["since"] > S["dip_wait_min"] * 60: return skip("no dip")
        if p is None: return
        price = self.record_price(mint, p)
        if price is None: return
        # Dec 5 2026 fix: "ran before the click" must compare like with like. analyst_price is a DexScreener
        # snapshot; once live pool prices arrive, use the first live price seen while waiting as the reference.
        if o.get("ref_price") is None or (p.get("_live") and not o.get("ref_live")):
            o["ref_price"] = price; o["ref_live"] = bool(p.get("_live"))
        h10 = self.high(mint, S["high_window_min"])
        dd = 100 * (1 - price / h10) if h10 else 0
        o["max_dd"] = max(o.get("max_dd", 0), dd)
        if o["max_dd"] > S["crash_pct"]: return skip(f"crash -{o['max_dd']:.0f}%")
        if self.day_pnl() <= -S["daily_loss_halt_usd"]: return skip(f"daily loss halt (day P&L ${self.day_pnl():.2f})")
        m5 = (p.get("txns") or {}).get("m5") or {}
        m5ok = (m5.get("sells") or 0) <= S["sell_buy_ratio"] * (m5.get("buys") or 0)
        if o.get("armed_at") is None:
            if not (dd >= S["dip_pct"] and m5ok): return
            o["armed_at"] = now(); o["low"] = price; o["low_t"] = now()
            self.log.event("executor", "info", msg="dip armed, waiting for bounce", mint=mint, symbol=coin["symbol"], dip_pct=round(dd, 1), price=price, live=bool(p.get("_live")))
        if price < o["low"]: o["low"] = price; o["low_t"] = now()
        bounce = 100 * (price / o["low"] - 1)
        if not (bounce >= S["bounce_pct"] and now() - o["low_t"] >= S["bounce_settle_s"] and dd >= S["bounce_min_dd"] and m5ok): return
        # RE-CHECK
        liq = (p.get("liquidity") or {}).get("usd") or 0
        if o["scan_liq"] and liq < o["scan_liq"] * (1 - S["recheck_liq_drop"] / 100): return skip("liquidity dropping")
        ref = o.get("ref_price") or coin.get("analyst_price")
        if ref and price > ref * (1 + S["recheck_price_up"] / 100): return skip(f"ran before the click (+{100 * (price / ref - 1):.0f}% vs {'live' if o.get('ref_live') else 'DexScreener'} ref)")
        if self.cash < o["size"]: return skip("no free cash")
        bal = await self.creator_balance(coin["creator"], mint)
        if bal is None: return skip("no data: dev balance at re-check")
        if coin.get("creator_bal_analyst") is not None and bal < coin["creator_bal_analyst"]: return skip("dev sold while we waited")
        # PAPER BUY (no click, no order): fill at DexScreener price (+ optional slippage), fee per fees.py
        size = o["size"]; f = fee(size); fill = price * (1 + S["slippage_pct"] / 100)
        tokens = (size - f) / fill
        self.waiting.pop(mint); self.cash -= size
        pos = dict(coin=coin, mint=mint, symbol=coin["symbol"], opened_at=now(), entry=fill, tokens=tokens, cost=size, fees=f,
                   peak=fill, stop=fill * (1 - S["stop_pct"] / 100), tp_done=False, last_price=price, no_price=0,
                   last_liq=liq, creator_bal_buy=bal, last_dev=now(), realized=0.0, score=o["score"])
        self.positions[mint] = pos; self.stats["paper_buys"] += 1
        self.log.event("executor", "buy", mint=mint, symbol=coin["symbol"], usd=size, fee=f, entry=fill, dip_from_high10=round(dd, 1), bounce_from_low=round(bounce, 1), max_dip=round(o["max_dd"], 1), live_price=bool(p.get("_live")),
                       cash_after=round(self.cash, 2), chart=f"https://dexscreener.com/solana/{coin.get('pool')}")
        self.log.trade(side="buy", mint=mint, symbol=coin["symbol"], usd=size, fee_usd=f, price=fill, tokens=tokens, score=o["score"],
                       reason=f"dip {dd:.1f}% under 10-min high; bounce +{bounce:.1f}% off low (max dip {o['max_dd']:.1f}%)", pool=coin.get("pool"))

    def sell(self, mint, pct, reason, price):
        pos = self.positions[mint]
        qty = pos["tokens"] * pct / 100
        gross = qty * price * (1 - S["slippage_pct"] / 100)
        f = min(fee(gross), gross)
        net = gross - f
        pos["tokens"] -= qty; pos["fees"] += f; pos["realized"] += net; self.cash += net
        self.log.event("risk" if reason not in ("take profit 2x",) else "executor", "sell", mint=mint, symbol=pos["symbol"], pct=pct,
                       reason=reason, price=price, gross=round(gross, 4), fee=f, net=round(net, 4), cash_after=round(self.cash, 2))
        self.log.trade(side="sell", mint=mint, symbol=pos["symbol"], pct=pct, price=price, gross_usd=gross, fee_usd=f, net_usd=net, reason=reason)
        if pct >= 100 or pos["tokens"] <= 1e-12:
            pos["closed_at"] = now(); pos["exit_reason"] = reason; pos["pnl"] = pos["realized"] - pos["cost"]
            self.closed.append(pos); self.positions.pop(mint)
            self.shadow[mint] = (pos["symbol"], now() + S["shadow_min"] * 60)
            self.add_day_pnl(pos["pnl"])

    async def risk_check(self, mint, p):
        pos = self.positions[mint]
        price = self.record_price(mint, p) if p else None
        if price is None:
            pos["no_price"] = pos["no_price"] or now()
            if now() - pos["no_price"] >= S["no_price_s"]:
                self.sell(mint, 100, "no price (filled at LAST KNOWN price - real exit may be far worse)", pos["last_price"])
            return
        pos["no_price"] = 0; pos["last_price"] = price
        liq = (p.get("liquidity") or {}).get("usd") or 0
        if price <= pos["stop"]: return self.sell(mint, 100, "breakeven stop" if pos.get("be") else "stop", price)
        if S.get("be_trigger_pct") and not pos.get("be") and price >= pos["entry"] * (1 + S["be_trigger_pct"] / 100):
            pos["be"] = True; pos["stop"] = max(pos["stop"], pos["entry"])
            self.log.event("risk", "info", msg=f"+{S['be_trigger_pct']}% reached, stop moved to entry (breakeven)", mint=mint, symbol=pos["symbol"], price=price, stop=pos["stop"])
        if now() - pos["opened_at"] >= S["dead_hours"] * 3600 and price < pos["entry"] * (1 + S["dead_min_gain"] / 100):
            return self.sell(mint, 100, "dead money", price)
        if liq <= 0 or (pos["last_liq"] and liq < pos["last_liq"] * (1 - S["pulled_drop"] / 100)):
            return self.sell(mint, 100, "pulled", price)
        pos["last_liq"] = liq
        if now() - pos["last_dev"] >= 60:
            pos["last_dev"] = now()
            bal = await self.creator_balance(pos["coin"]["creator"], mint)
            if bal is not None and pos["creator_bal_buy"] and bal < pos["creator_bal_buy"] * (1 - S["dev_dump_pct"] / 100):
                return self.sell(mint, 100, "dev dumping", price)
        if not pos["tp_done"] and price >= pos["entry"] * S["tp_mult"]:
            pos["tp_done"] = True; pos["peak"] = price
            return self.sell(mint, S["tp_sell_pct"], "take profit 2x", price)
        if pos["tp_done"]:
            pos["peak"] = max(pos["peak"], price)
            if price <= pos["peak"] * (1 - S["trail_pct"] / 100): return self.sell(mint, 100, "trailing stop 40%", price)

    # ---------- misc ----------
    async def safe(self, coro, bot, mint):
        try: await coro
        except Exception as e:
            import traceback
            self.stats["errors"] += 1
            self.log.event(bot, "error", mint=mint, error=repr(e)[:200], tb=traceback.format_exc()[-600:])

    async def rugs_loop(self):
        while now() < self.stop_at:
            j = await self.get_json("rugcheck", f"{RUG}/stats/rugs/ticker?limit=50")
            for it in (j or {}).get("items", []):
                self.rug_mints.add(it.get("mint"))
                if it.get("creator"): self.rug_creators.add(it["creator"])
            await asyncio.sleep(60)

    async def status_loop(self):
        while now() < self.stop_at:
            await asyncio.sleep(300)
            self.write_summary(final=False)

    def write_summary(self, final):
        realized = sum(p["pnl"] for p in self.closed)
        fees_total = sum(p["fees"] for p in self.closed) + sum(p["fees"] for p in self.positions.values())
        s = dict(final=final, written_ct=ts_ct(), started_ct=ts_ct(self.started), ends_ct=ts_ct(self.stop_at), paused_min=round(getattr(self, "paused_s", 0) / 60, 1),
                 mode="PAPER (no money, no orders)", start_cash=S["paper_start_cash"], cash=round(self.cash, 4),
                 open_positions=len(self.positions), waiting_for_dip=len(self.waiting), closed_trades=len(self.closed),
                 realized_pnl_after_fees=round(realized, 4), fees_paid=round(fees_total, 4), stats=dict(self.stats),
                 sources={k: dict(v) for k, v in self.sources.items()}, room_now=len(self.room),
                 closed=[dict(symbol=p["symbol"], mint=p["mint"], opened_ct=ts_ct(p["opened_at"]), closed_ct=ts_ct(p["closed_at"]),
                              cost=p["cost"], returned=round(p["realized"], 4), pnl=round(p["pnl"], 4), fees=round(p["fees"], 4),
                              exit=p["exit_reason"], rules_version=S["rules_version"]) for p in self.closed],
                 rules_version=S["rules_version"], settings=S,
                 notes=f"Paper fills use DexScreener price with {S['slippage_pct']}% slippage against each fill (entry and exit) plus the fee model; no real quote, so real results could still differ.")
        with open(os.path.join(self.args.out, "summary.json"), "w") as fh: json.dump(s, fh, indent=1, default=str)

    async def run(self):
        self.started = now()
        self.log.event("main", "info", msg="PAPER run start", minutes=self.args.minutes, start_cash=S["paper_start_cash"],
                       rpc=self.rpc_url, strict_bundles=self.args.strict_bundles,
                       rules_version=S["rules_version"], slippage_pct=S["slippage_pct"])
        await self.load_carry()
        tasks = [asyncio.create_task(x) for x in (self.ws_loop(), self.scan_loop(), self.risk_loop(), self.rugs_loop(), self.status_loop())]
        # Pause-aware end (Dec 7, 2026): the box pauses between routine wakes, so a wall-clock end left run 29
        # with only ~17 of 150 minutes of real scanning. Any loop gap over 30 s is treated as a box pause and the
        # planned end (and the no-new-buys line) moves later by that gap, so each run gets its full active time.
        # Hard cap: never run past started + max_wall_hours of wall clock.
        self.paused_s = 0.0
        hard_cap = self.started + self.args.max_wall_hours * 3600
        self._tick = now()
        while now() < min(self.stop_at, hard_cap):
            await asyncio.sleep(min(5, max(0, self.stop_at - now())))
            self.check_pause()
        if self.stop_at > hard_cap:
            self.stop_at = hard_cap
            self.log.event("main", "info", msg="hard wall-clock cap reached", max_wall_hours=self.args.max_wall_hours)
        await asyncio.sleep(S["risk_poll_s"] + 2)  # let risk_loop close at lock time
        for t in tasks: t.cancel()
        for mint in list(self.waiting):
            o = self.waiting.pop(mint)
            coin = o.get("coin") or {}
            self.remember_carry(coin, o.get("score"), o.get("scan_liq") or coin.get("scan_liq"), "run ended while waiting for dip")
        self.save_carry()
        self.write_summary(final=True)
        self.log.event("main", "info", msg="PAPER run end", cash=round(self.cash, 2), closed=len(self.closed), stats=dict(self.stats))
        await self.http.aclose()

def main():
    ap = argparse.ArgumentParser(description="PAPER-only dip-buy simulator (no exchange account, no money, public data only)")
    ap.add_argument("--minutes", type=float, default=120, help="run length; at the end every open paper position is closed (lock time)")
    ap.add_argument("--max-wall-hours", type=float, default=12, help="hard wall-clock cap even if box pauses keep moving the end")
    ap.add_argument("--lock-buffer-min", type=float, default=15, help="no new paper buys this many minutes before the end")
    ap.add_argument("--out", default=os.path.join(HERE, "runs", datetime.now(CT).strftime("%Y%m%d-%H%M")))
    ap.add_argument("--rpc", default=os.environ.get("PAPER_RPC_URL", "https://api.mainnet-beta.solana.com"))
    ap.add_argument("--strict-bundles", action="store_true", help="treat RugCheck's empty insiders graph [] as 'no data' = red")
    ap.add_argument("--slippage-pct", type=float, default=1.0, help="per-side slippage against paper fills (default 1%%, R19+)")
    ap.add_argument("--rules", choices=["R22", "R23"], default="R23",
                    help="R23 = R23 playbook rules in sim_r23.py (default since Dec 10, 2026); R22 = the dip-buy rules in this file")
    a = ap.parse_args(); S["slippage_pct"] = a.slippage_pct
    if a.rules == "R23":
        import sim_r23  # PAPER ONLY; imports this file as module "sim" and overrides the rules
        return sim_r23.run(a)
    asyncio.run(Sim(a).run())

if __name__ == "__main__":
    main()
