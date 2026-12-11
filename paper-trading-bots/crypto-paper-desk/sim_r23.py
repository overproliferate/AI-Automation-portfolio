#!/usr/bin/env python3
"""
R23 rules for the PAPER-ONLY simulator (Dec 10, 2026). Started from sim.py: `sim.py --rules R23` (default).
`sim.py --rules R22` runs the old R22 dip-buy rules unchanged.

Source: a public meme-coin trading playbook (Dec 2026 edition) chosen by the owner as the rule set to test.
Mapped to free public data only (PumpPortal free stream, DexScreener tokens/v1, RugCheck public report and
insiders graph, public Solana RPC). Mapping table: see RULES.md.

Same hard limits as sim.py: no trading-app or tracker login or API, no wallet, no keys, no orders, nothing sent
on-chain, no referral links. Prices are never invented; missing data = red.
"""
import asyncio, json, os
from collections import defaultdict

import sim
from sim import now, ts_ct, clamp, fee, norm_name, RUG

S = sim.S

R23 = dict(
    rules_version="R23",
    # ---- §4 Migrated column filters (Final Stretch is not traded, see G3 note in README) ----
    min_vol_usd=30000,          # §4 Migrated "Volume ($) min 30000" -> DexScreener h24 volume summed over the mint's Solana pairs
    min_fees_sol=0.1,           # §4 "Global fees paid >= 0.1 SOL" -> proxy: h24 volume x fee_rate_proxy_pct / SOL price
    fee_rate_proxy_pct=0.25,    # proxy assumption (low end of PumpSwap's pool fee); not the source's own number
    # ---- G3 liquidity / §14 checklist ----
    min_liq_usd=10000,          # G3 "skip pools under about $10-15k" (low end = R22 floor, never loosened)
    pool_cap_pct=2,             # G3 position <= 1-2% of pool liquidity
    max_top10_pct=30,           # §14 checklist / G11 "top-10 <= about 25-30%" (stricter than the >40% veto)
    dev_max_pct=5,              # G11 dev 0-5%
    insiders_max_pct=20,        # G11 bundlers < 10-20% (RugCheck insider networks as the bundler proxy)
    dev_plus_insiders_max_pct=25,  # §14 hard veto "dev + bundlers > 25%"
    bundle_max=5, lp_locked_min_pct=99, delegate_max=10,  # kept from R22 (G11 bundle and LP checks)
    # ---- size: fixed $5 pretend ticket (see README: fee table makes $5 the cheapest % point under $47.50) ----
    ticket_usd=5.0,
    guardrail_bankroll_usd=250.0,  # notional bankroll that makes $5 = G2's 2%; G4/G5 percentages are taken of this
    max_open=5, max_deployed_pct=10,                  # G4: <= 5 open, <= 10% of bankroll deployed ($25)
    daily_loss_pct=5, weekly_loss_pct=15,             # G5: -5% day ($12.50) -> no new buys that CT day; -15% week ($37.50) -> pause
    cooldown_losses=3, cooldown_min=30,               # G9
    # ---- §14 rubric, bands scaled to the 4 measurable categories (A, B, E, F minus G; max 40) ----
    eligible_measured=27,       # playbook ">= 40 of 60" = 66.7% -> 27 of 40
    watch_measured=20,          # playbook "30-39 watchlist" = 50% -> 20 of 40
    rescore_min=15, rescore_max=2,   # "re-score in 15-30 min"; at most 2 re-scores per coin
    unknown_C=5, unknown_D=2,   # reported only (full-scale estimate); not used for the decision
    # ---- exits G6-G8 ----
    stop_pct=30,                # G7 hard stop -30 to -40% -> -30%
    tp_mult=2.0, tp_sell_pct=50,                 # G6 sell 50% at 2x
    tp2_mult=4.0, tp2_sell_pct_of_orig=25,       # G6 sell 25% more at 4x
    trail_pct=35,               # G6 / §15 template: trail the rest, -35% from peak
    time_stop_min=30, time_stop_min_gain=5,      # G8 no progress in 30 min -> exit ("progress" = +5%, R22's dead-money line)
    be_trigger_pct=0,           # R20 breakeven stop is not part of R23
    entry_wait_s=120, recheck_price_up=15, recheck_liq_drop=20,  # market entry; R22 re-check values kept (gap)
    max_trades_night=30,
    r23_note="R23 ignores the R22-only keys dip_pct, crash_pct, bounce_*, dip_wait_min, risk_per_trade_pct, full_size_score, pass_score, daily_loss_halt_usd, dead_hours.",
)

BAD_EXT = ("transferFeeConfig", "transferHook", "permanentDelegate", "nonTransferable", "confidentialTransferMint")


def tier(x, cuts, vals):
    for c, v in zip(cuts, vals):
        if x < c: return v
    return vals[-1]


class SimR23(sim.Sim):
    def __init__(self, args):
        super().__init__(args)
        self.loss_streak = 0
        self.cooldown_until = 0
        self.rescores = defaultdict(int)

    # ---- daily / weekly R23 P&L (own file, so R22 history stays separate) ----
    def week_pnl(self):
        try:
            with open(sim.DAILY_PATH) as fh: d = json.load(fh)
        except Exception: return 0.0
        from datetime import datetime, timedelta
        today = datetime.now(sim.CT).date()
        keys = {(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)}
        return sum(float(v.get("realized", 0)) for k, v in d.items() if k in keys)

    def shift_timers(self, gap):
        super().shift_timers(gap)
        if self.cooldown_until: self.cooldown_until += gap

    async def dex_batch(self, mints):
        out, allvol, socials = {}, defaultdict(float), {}
        mints = list(mints)
        for i in range(0, len(mints), 30):
            chunk = mints[i:i + 30]
            j = await self.get_json("dexscreener", sim.DEX + ",".join(chunk))
            if j is None: continue
            for p in j:
                if p.get("chainId") != "solana": continue
                m = p.get("baseToken", {}).get("address")
                if m not in chunk: continue
                allvol[m] += float((p.get("volume") or {}).get("h24") or 0)
                inf = p.get("info") or {}
                socials[m] = socials.get(m, False) or bool(inf.get("socials") or inf.get("websites"))
                if p.get("dexId") != "pumpswap": continue
                if m not in out or (p.get("liquidity") or {}).get("usd", 0) > (out[m].get("liquidity") or {}).get("usd", 0):
                    out[m] = p
        for m, p in out.items():
            p["_vol_all_h24"] = allvol.get(m, 0.0); p["_socials"] = socials.get(m, False)
        return out

    def sol_usd_from(self, p):
        try:
            if (p.get("quoteToken") or {}).get("address") == sim.WSOL and p.get("priceNative") and p.get("priceUsd"):
                self.sol_usd = float(p["priceUsd"]) / float(p["priceNative"])
        except Exception: pass
        return self.sol_usd

    # ---------- Scanner: R22 scanner + §4 Migrated volume/fees gate ----------
    async def scan_one(self, mint, coin, p):
        self.check_pause()
        age_room = (now() - coin["migrated_at"]) / 60
        if age_room > S["room_max_min"]:
            liq_at_drop = (p.get("liquidity") or {}).get("usd") if p is not None else None
            self.room.pop(mint, None); self.stats["scanner_drops"] += 1
            self.log.event("scanner", "drop", mint=mint, reason=f"{S['room_max_min']} min without pass",
                           waiting_on=coin.get("wait_reason"), dex_known=p is not None, liquidityUsd=liq_at_drop)
            return
        if p is None: coin["wait_reason"] = "not on DexScreener yet"; return
        self.record_price(mint, p)
        coin["pool"] = p.get("pairAddress")
        coin["name"] = coin["name"] or p["baseToken"].get("name"); coin["symbol"] = coin["symbol"] or p["baseToken"].get("symbol")
        if (p.get("liquidity") or {}).get("usd") is None: coin["wait_reason"] = "no liquidity figure"; return
        liq = p["liquidity"]["usd"]
        h1 = (p.get("priceChange") or {}).get("h1") or 0
        if liq >= S["min_liq_usd"] and coin["scan_liq"] is None: coin["scan_liq"] = liq
        if h1 > S["max_h1_pct"]: return self.kill(mint, coin, f"+{h1:.0f}% in 1h")
        for k in (norm_name(coin["name"]), norm_name(coin["symbol"])):
            for rk, rm in self.runners.items():
                if rm != mint and len(k) >= 3 and (k == rk or k in rk or rk in k):
                    return self.kill(mint, coin, f"copycat of {rk}")
        last = coin["holders_hist"][-1][0] if coin["holders_hist"] else 0
        pc = p.get("pairCreatedAt"); pool_age = (now() - pc / 1000) / 60 if pc else age_room
        due_pass = pool_age >= S["min_pool_age_min"]
        snap = None
        if now() - last >= 300 or due_pass:
            snap = await self.holders_snapshot(coin)
            if snap is None and due_pass: return self.kill(mint, coin, "no data: holders/top10 (RPC refused)")
            if snap and snap[1] is not None and snap[1] > S["max_top10_pct"]:
                return self.kill(mint, coin, f"top 10 hold {snap[1]:.0f}%")
        if not due_pass: coin["wait_reason"] = "pool under 10 min"; return
        hist = coin["holders_hist"]; cur = hist[-1]
        old = [h for (t, h) in hist if t <= cur[0] - 9 * 60]
        if not old: coin["wait_reason"] = "need 10-min holder snapshot"; return
        growth = cur[1] / old[-1] - 1 if old[-1] else 0
        if growth < S["min_holders_growth"]: return self.kill(mint, coin, f"holders leaving {growth*100:.0f}% in 10m")
        if liq < S["min_liq_usd"]: coin["wait_reason"] = f"liquidity ${liq:,.0f} under ${S['min_liq_usd']:,}"; return
        vol24 = p.get("_vol_all_h24") or float((p.get("volume") or {}).get("h24") or 0)
        if vol24 < S["min_vol_usd"]: coin["wait_reason"] = f"volume ${vol24:,.0f} under ${S['min_vol_usd']:,}"; return
        sol = self.sol_usd_from(p)
        if not sol: coin["wait_reason"] = "no SOL price for the fees proxy"; return
        fees_sol = vol24 * S["fee_rate_proxy_pct"] / 100 / sol
        if fees_sol < S["min_fees_sol"]: coin["wait_reason"] = f"fees proxy {fees_sol:.2f} SOL"; return
        out = dict(mint=mint, name=coin["name"], symbol=coin["symbol"], pool=coin["pool"], liquidityUsd=liq,
                   top10Pct=snap[1] if snap else None, h1ChangePct=h1, ageMin=round(pool_age, 1), vol24=round(vol24),
                   feesSolProxy=round(fees_sol, 2), holdersGrowth=round(growth, 3), stage="Migrated")
        coin["holders_growth"] = growth
        self.room.pop(mint, None); self.seen_pass.add(mint); self.stats["scanner_pass"] += 1
        self.log.event("scanner", "pass", **out)
        asyncio.create_task(self.safe(self.analyst(coin, p), "analyst", mint))

    # ---------- Safety (G11 + §14 vetoes) and §14 rubric ----------
    async def analyst(self, coin, p0, attempt=0):
        mint = coin["mint"]; layers = []
        def red(n, name, value, source):
            layers.append(dict(n=n, name=name, passed=False, value=value, source=source))
            self.stats["analyst_red"] += 1; self.stats[f"red_layer_{n}"] += 1; self.rejected.add(mint)
            self.log.event("analyst", "audit_red", mint=mint, symbol=coin["symbol"], layer=n, name=name, value=value, layers=layers, attempt=attempt)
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
        if rep is None: return red(3, "Token extras", "no data: RugCheck report", "rugcheck")
        ext = rep.get("token_extensions") or {}
        bad = [k for k in BAD_EXT if ext.get(k) not in (None, False, {}, [])]
        if "frozen" in str(ext.get("defaultAccountState") or "").lower(): bad.append("defaultAccountState frozen")
        tf = rep.get("transferFee") or {}
        if isinstance(tf, dict) and (tf.get("pct") or 0) > 0: bad.append(f"transfer fee {tf.get('pct')}%")
        if bad: return red(3, "Token extras", "sell-blocking/tax extension: " + ", ".join(bad), "rugcheck")
        ok(3, "Token extras", "none unusual", "rugcheck")

        creator = coin["creator"] or rep.get("creator")
        bal_now = await self.creator_balance(creator, mint)
        coin["creator_bal_analyst"] = bal_now
        if creator is None or bal_now is None or supply is None: return red(4, "Dev wallet", "no data: dev", "rpc")
        dev_pct = 100 * bal_now / supply
        if dev_pct >= S["dev_max_pct"]: return red(4, "Dev wallet", f"dev holds {dev_pct:.1f}%", "rpc")
        if coin.get("creator_bal_mig") is None: return red(4, "Dev wallet", "no data: dev (balance at migration unknown)", "rpc")
        if bal_now < coin["creator_bal_mig"]: return red(4, "Dev wallet", "dev sold", "rpc")
        ct = rep.get("creatorTokens") or []
        other = {t.get("mint") if isinstance(t, dict) else t for t in ct if t}
        other |= {m for m, c in self.created.items() if c.get("creator") == creator and m != mint}
        other.discard(mint)
        nrug = len(other & self.rug_mints) + (1 if creator in self.rug_creators else 0)
        if nrug: return red(4, "Dev wallet", f"dev rugged {nrug} before", "rugcheck ticker")
        ok(4, "Dev wallet", f"{dev_pct:.1f}% · sold 0 · {len(other)} other launches", "rpc")

        accs = await self.token_accounts(mint)
        if accs is None: return red(5, "Top 10", "no data: top10", "rpc")
        holders, top10, by_owner = self.holders_top10(accs, supply, {coin.get("pool"), coin.get("curve")})
        if top10 is None or top10 > S["max_top10_pct"]: return red(5, "Top 10", f"top 10 hold {top10:.0f}%" if top10 else "no data", "rpc")
        ok(5, "Top 10", f"{top10:.1f}%", "rpc")

        mk = next((m for m in rep.get("markets") or [] if m.get("pubkey") == coin.get("pool")), None)
        lp = (mk or {}).get("lp") or {}
        if not mk or lp.get("lpLockedPct") is None: return red(6, "LP", "no data: LP", "rugcheck")
        fresh = (await self.dex_batch([mint])).get(mint) or p0
        liq_now = (fresh.get("liquidity") or {}).get("usd") or 0
        if lp["lpLockedPct"] < S["lp_locked_min_pct"]: return red(6, "LP", f"LP not burned/locked ({lp['lpLockedPct']:.0f}%)", "rugcheck")
        if liq_now < S["min_liq_usd"]: return red(6, "LP", f"liquidity ${liq_now:,.0f} under floor", "dexscreener")
        if coin["scan_liq"] and liq_now < coin["scan_liq"] * (1 - S["liq_drop_since_scan_max"] / 100):
            return red(6, "LP", "liquidity down >50% since Scanner", "dexscreener")
        ok(6, "LP", f"{lp['lpLockedPct']:.0f}% burned/locked, ${liq_now:,.0f}", "rugcheck")

        graph = await self.get_json("rugcheck", f"{RUG}/tokens/{mint}/insiders/graph")
        if not isinstance(graph, list): return red(7, "Bundles/insiders", "no data: bundles", "rugcheck")
        if self.args.strict_bundles and len(graph) == 0: return red(7, "Bundles/insiders", "no data (empty graph, strict)", "rugcheck")
        holder_set = set(by_owner); parent = {}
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
        if bundled >= S["bundle_max"]: return red(7, "Bundles/insiders", f"{bundled} bundled wallets", "rugcheck")
        if ins_pct >= S["insiders_max_pct"]: return red(7, "Bundles/insiders", f"insiders hold {ins_pct:.0f}%", "rugcheck")
        if dev_pct + ins_pct > S["dev_plus_insiders_max_pct"]: return red(7, "Bundles/insiders", f"dev+insiders {dev_pct + ins_pct:.0f}%", "rugcheck")
        ok(7, "Bundles/insiders", f"biggest group {bundled}, insiders {ins_pct:.1f}%", "rugcheck")

        dels = defaultdict(int)
        for a in accs:
            if a["delegate"]: dels[a["delegate"]] += 1
        worst = max(dels.items(), key=lambda kv: kv[1]) if dels else None
        if worst and worst[1] > S["delegate_max"]: return red(8, "Delegations", f"{worst[1]} wallets -> {worst[0][:4]}...", "rpc")
        ok(8, "Delegations", "None" if not worst else f"max {worst[1]}", "rpc")

        risks = rep.get("risks") or []
        danger = [r.get("name") for r in risks if r.get("level") == "danger"
                  and not any(w in (r.get("name") or "") for w in ("Liquidity", "LP Providers"))]
        warns = [r.get("name") for r in risks if r.get("level") == "warn"]
        if danger: return red(9, "Platform warnings", "RugCheck danger: " + ", ".join(danger)[:150], "rugcheck")
        ok(9, "Platform warnings", "warn: " + ", ".join(warns)[:150] if warns else "none", "rugcheck")

        tx = fresh.get("txns") or {}; h1t = tx.get("h1") or {}
        if (h1t.get("sells") or 0) == 0 and (h1t.get("buys") or 0) >= 10:
            return red(10, "Honeypot proxy", f"{h1t.get('buys')} buys, 0 sells in 1h", "dexscreener")
        ok(10, "Honeypot proxy", f"sells in 1h: {h1t.get('sells') or 0}", "dexscreener")
        self.stats["analyst_pass_all"] += 1
        self.log.event("analyst", "audit_pass", mint=mint, symbol=coin["symbol"], layers=layers, holders=holders, attempt=attempt)

        # ---- §14 rubric ----
        vol = fresh.get("volume") or {}; pch = fresh.get("priceChange") or {}; m5 = tx.get("m5") or {}
        vh1, vm5 = float(vol.get("h1") or 0), float(vol.get("m5") or 0)
        b1, s1 = h1t.get("buys") or 0, h1t.get("sells") or 0
        b5, s5 = m5.get("buys") or 0, m5.get("sells") or 0
        mc = fresh.get("marketCap") or fresh.get("fdv") or 0
        A = tier(vh1, (5000, 15000, 50000, 150000), (1, 3, 5, 7, 9)) + (1 if vh1 and vm5 * 12 > vh1 else 0)
        growth = coin.get("holders_growth") or 0
        B = tier(b1, (50, 150, 400, 1000), (1, 3, 5, 7, 9)) + (1 if growth >= 0.2 else (-1 if growth < 0 else 0))
        if liq_now < 10000: E = 1
        elif s5 > S["sell_buy_ratio"] * max(b5, 1): E = 2
        elif (pch.get("h1") or 0) > 150 and (pch.get("m5") or 0) < -10: E = 2
        else:
            E = 5 if liq_now < 30000 or not mc or liq_now / mc < 0.1 else 7
            E += (1 if b1 >= s1 else 0) + (1 if (pch.get("m5") or 0) >= 0 and (pch.get("h1") or 0) >= 0 else 0) + (1 if vh1 and vm5 * 12 >= vh1 else 0)
        F = tier(top10, (15, 20, 25, 30.0001), (9, 8, 6, 5, 2)) - (1 if 10 <= ins_pct < 20 else 0) - (1 if bundled >= 3 else 0) - (1 if dev_pct > 1 else 0) + (1 if holders >= 500 else 0)
        A, B, E, F = (int(clamp(x, 0, 10)) for x in (A, B, E, F))
        gnotes, G = [], 0
        me = self.created.get(mint)
        keys = {k for k in (norm_name(coin.get("name")), norm_name(coin.get("symbol"))) if len(k) >= 3}
        if me and any(m != mint and c["t"] < me["t"] and keys & {norm_name(c.get("name")), norm_name(c.get("symbol"))} for m, c in self.created.items()):
            G += 3; gnotes.append("same-name token launched earlier (clone risk)")
        if len(other) >= 2: G += 2; gnotes.append(f"dev has {len(other)} other launches")
        if warns: G += min(3, len(warns)); gnotes.append(f"{len(warns)} RugCheck warnings")
        if not fresh.get("_socials"): G += 1; gnotes.append("no socials/website on DexScreener")
        if (pch.get("h1") or 0) > 150: G += 2; gnotes.append(f"extended +{pch.get('h1'):.0f}% in 1h")
        top_owners = [o for o, v in sorted(by_owner.items(), key=lambda kv: -kv[1]) if o not in (coin.get("pool"), coin.get("curve"))][:S["fresh_top"]]
        fresh_n, got = 0, 0
        for o in top_owners:
            sig = await self.rpc("getSignaturesForAddress", [o, {"limit": 20}]); await asyncio.sleep(0.5)
            if sig is None: continue
            got += 1; fresh_n += len(sig) < S["fresh_sigs"]
        fresh_pct = 100 * fresh_n / got if got else None
        if fresh_pct is not None and fresh_pct >= S["max_fresh_pct"]: G += 2; gnotes.append(f"fresh wallets {fresh_pct:.0f}% of top 20")
        G = min(10, G)
        measured = A + B + E + F - G
        full_est = measured + S["unknown_C"] + S["unknown_D"]
        band = "eligible" if measured >= S["eligible_measured"] else ("watchlist" if measured >= S["watch_measured"] else "pass")
        self.stats["scored"] += 1; self.stats[f"band_{band}"] += 1
        self.log.event("analyst", "score", mint=mint, symbol=coin["symbol"], A=A, B=B, C="not measured", D="not measured", E=E, F=F, G=-G,
                       g_notes=gnotes, measured=measured, measured_max=40, full_scale_estimate=full_est, band=band, attempt=attempt,
                       snapshot=dict(mc=mc, liq=liq_now, vol_h1=vh1, buys_h1=b1, sells_h1=s1, top10=round(top10, 1), dev=round(dev_pct, 2),
                                     insiders=round(ins_pct, 1), holders=holders))
        if band == "watchlist" and self.rescores[mint] < S["rescore_max"] and now() < self.no_new_buys_at:
            self.rescores[mint] += 1
            asyncio.create_task(self.safe(self.rescore(coin), "analyst", mint)); return
        if band != "eligible":
            self.rejected.add(mint); return
        self.stats["score_pass"] += 1
        coin["analyst_price"] = float(fresh.get("priceUsd")) if fresh.get("priceUsd") else None
        coin["creator"] = creator
        await self.brain(coin, measured, liq_now)

    async def rescore(self, coin):
        await asyncio.sleep(S["rescore_min"] * 60)
        if now() >= self.no_new_buys_at: return
        p = (await self.dex_batch([coin["mint"]])).get(coin["mint"])
        if p is None: return
        await self.analyst(coin, p, attempt=self.rescores[coin["mint"]])

    # ---------- Brain: fixed $5 ticket + G4/G5/G9 ----------
    async def brain(self, coin, score, liq):
        mint = coin["mint"]
        def skip(r): self.stats["brain_skip"] += 1; self.log.event("brain", "skip", mint=mint, symbol=coin.get("symbol"), reason=r)
        if now() >= self.no_new_buys_at:
            self.remember_carry(coin, score, liq, "lock time near, no new buys")
            return skip("lock time near, no new buys")
        bank = S["guardrail_bankroll_usd"]
        if self.trades_night >= S["max_trades_night"]: return skip("max trades")
        if self.day_pnl() <= -bank * S["daily_loss_pct"] / 100: return skip(f"G5 daily loss limit (day P&L ${self.day_pnl():.2f})")
        if self.week_pnl() <= -bank * S["weekly_loss_pct"] / 100: return skip(f"G5 weekly loss limit (7-day P&L ${self.week_pnl():.2f}); pause and review")
        if now() < self.cooldown_until: return skip(f"G9 cool-down after {S['cooldown_losses']} losses, until {ts_ct(self.cooldown_until)}")
        if mint in self.positions or mint in self.waiting: return skip("already held/waiting")
        n_open = len(self.positions) + len(self.waiting)
        deployed = sum(p["cost"] for p in self.positions.values()) + sum(o["size"] for o in self.waiting.values())
        size = S["ticket_usd"]
        if n_open >= S["max_open"]: return skip(f"G4 {n_open} open")
        if deployed + size > bank * S["max_deployed_pct"] / 100 + 1e-9: return skip(f"G4 deployed ${deployed:.2f}")
        if liq and size > liq * S["pool_cap_pct"] / 100: return skip("G3 size over 2% of pool liquidity")
        if self.free_cash() < size: return skip("no free cash")
        self.log.event("brain", "size", mint=mint, symbol=coin.get("symbol"), score=score, sizeUsd=size,
                       pctOfGuardrailBankroll=round(100 * size / bank, 2), free_cash=round(self.free_cash(), 2), fee_each_way=fee(size))
        self.waiting[mint] = dict(coin=coin, size=size, score=score, since=now(), scan_liq=coin.get("scan_liq"))
        self.trades_night += 1

    # ---------- Executor: market entry at the live price (no dip rule in the playbook) ----------
    async def dip_check(self, mint, p):
        self.check_pause()
        if mint not in self.waiting: return
        o = self.waiting[mint]; coin = o["coin"]
        def skip(r):
            self.waiting.pop(mint, None); self.stats["exec_skip"] += 1
            self.shadow[mint] = (coin.get("symbol"), now() + S["shadow_min"] * 60)
            self.log.event("executor", "skip", mint=mint, symbol=coin.get("symbol"), reason=r)
        if now() - o["since"] > S["entry_wait_s"]: return skip("no price to fill within 2 min")
        if p is None: return
        price = self.record_price(mint, p)
        if price is None: return
        if not p.get("_live") and now() - o["since"] < 10: return  # give the live pool price a few ticks first
        ref = coin.get("analyst_price")
        if ref and price > ref * (1 + S["recheck_price_up"] / 100):
            return skip(f"ran +{100 * (price / ref - 1):.0f}% after scoring (rubric must be re-run at the current price)")
        liq = (p.get("liquidity") or {}).get("usd") or 0
        if o["scan_liq"] and liq < o["scan_liq"] * (1 - S["recheck_liq_drop"] / 100): return skip("liquidity dropping")
        if self.cash < o["size"]: return skip("no free cash")
        bal = await self.creator_balance(coin["creator"], mint)
        if bal is None: return skip("no data: dev balance at re-check")
        if coin.get("creator_bal_analyst") is not None and bal < coin["creator_bal_analyst"]: return skip("dev sold before fill")
        size = o["size"]; f = fee(size); fill = price * (1 + S["slippage_pct"] / 100)
        tokens = (size - f) / fill
        self.waiting.pop(mint); self.cash -= size
        pos = dict(coin=coin, mint=mint, symbol=coin["symbol"], opened_at=now(), entry=fill, tokens=tokens, orig_tokens=tokens, cost=size, fees=f,
                   peak=fill, stop=fill * (1 - S["stop_pct"] / 100), tp_done=False, tp2_done=False, last_price=price, no_price=0,
                   last_liq=liq, creator_bal_buy=bal, last_dev=now(), realized=0.0, score=o["score"])
        self.positions[mint] = pos; self.stats["paper_buys"] += 1
        self.log.event("executor", "buy", mint=mint, symbol=coin["symbol"], usd=size, fee=f, entry=fill, live_price=bool(p.get("_live")),
                       score_measured=o["score"], cash_after=round(self.cash, 2), chart=f"https://dexscreener.com/solana/{coin.get('pool')}")
        self.log.trade(side="buy", mint=mint, symbol=coin["symbol"], usd=size, fee_usd=f, price=fill, tokens=tokens, score=o["score"],
                       reason="R23 market entry after rubric (measured score >= 27/40)", pool=coin.get("pool"))

    def sell(self, mint, pct, reason, price):
        super().sell(mint, pct, reason, price)
        if mint not in self.positions and self.closed and self.closed[-1]["mint"] == mint:
            pnl = self.closed[-1]["pnl"]
            if pnl < 0:
                self.loss_streak += 1
                if self.loss_streak >= S["cooldown_losses"]:
                    self.cooldown_until = now() + S["cooldown_min"] * 60; self.loss_streak = 0
                    self.log.event("brain", "info", msg=f"G9: {S['cooldown_losses']} losses in a row, no new buys until {ts_ct(self.cooldown_until)}")
            else:
                self.loss_streak = 0

    # ---------- Risk: G6 ladder, G7 stop + invalidation, G8 time stop ----------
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
        if price <= pos["stop"]: return self.sell(mint, 100, f"stop -{S['stop_pct']}%", price)
        if liq <= 0 or (pos["last_liq"] and liq < pos["last_liq"] * (1 - S["pulled_drop"] / 100)):
            return self.sell(mint, 100, "invalidation: liquidity pulled", price)
        pos["last_liq"] = liq
        if now() - pos["last_dev"] >= 60:
            pos["last_dev"] = now()
            bal = await self.creator_balance(pos["coin"]["creator"], mint)
            if bal is not None and pos["creator_bal_buy"] and bal < pos["creator_bal_buy"] * (1 - S["dev_dump_pct"] / 100):
                return self.sell(mint, 100, "invalidation: dev dumping", price)
        if not pos["tp_done"] and now() - pos["opened_at"] >= S["time_stop_min"] * 60 and price < pos["entry"] * (1 + S["time_stop_min_gain"] / 100):
            return self.sell(mint, 100, f"time stop {S['time_stop_min']} min", price)
        if not pos["tp_done"] and price >= pos["entry"] * S["tp_mult"]:
            pos["tp_done"] = True; pos["peak"] = price
            return self.sell(mint, S["tp_sell_pct"], "take profit 2x (50%)", price)
        if pos["tp_done"]:
            pos["peak"] = max(pos["peak"], price)
            if not pos["tp2_done"] and price >= pos["entry"] * S["tp2_mult"]:
                pos["tp2_done"] = True
                pct = min(100, 100 * pos["orig_tokens"] * S["tp2_sell_pct_of_orig"] / 100 / pos["tokens"]) if pos["tokens"] else 100
                return self.sell(mint, pct, "take profit 4x (25%)", price)
            if price <= pos["peak"] * (1 - S["trail_pct"] / 100):
                return self.sell(mint, 100, f"trailing stop {S['trail_pct']}%", price)


def run(args):
    S.update(R23)
    S["slippage_pct"] = args.slippage_pct
    sim.CARRY_PATH = os.path.join(sim.HERE, "carry-r23.json")
    sim.DAILY_PATH = os.path.join(sim.HERE, "daily-pnl-r23.json")
    asyncio.run(SimR23(args).run())
