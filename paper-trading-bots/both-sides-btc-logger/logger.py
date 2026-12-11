#!/usr/bin/env python3
"""Paper-only logger for the "buy both sides" strategy on BTC Up/Down 5m (+15m) markets.
READ-ONLY: only HTTP GET/POST to public *read* endpoints (clob /books, gamma events). No orders, no keys, no wallet.
"""
import json, os, sys, time, math, datetime as dt, subprocess, urllib.request, urllib.error, zoneinfo, signal

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data"); SUMM = os.path.join(BASE, "summaries")
STATE = os.path.join(DATA, "state.json")
PIDFILE = os.path.join(BASE, "logger.pid")
CT = zoneinfo.ZoneInfo("America/Chicago")
INTERVAL = float(os.environ.get("BS_INTERVAL", "6"))
STAKE = 10.0          # flat paper stake per trade (USD)
MIN_EDGE = 0.01       # trade when edge >= 1 cent per share-pair
FEE_RATE = 0.05       # BTC 5m/15m taker fee rate (docs.polymarket.com/trading/fees; verified live via gamma feeSchedule + clob fd)
FEE_EXP = 1
MIN_SHARES = 5        # market orderMinSize
UA = {"User-Agent": "Mozilla/5.0 (paper-logger; read-only)", "Content-Type": "application/json"}
GAMMA = "https://gamma-api.polymarket.com"; CLOB = "https://clob.polymarket.com"; USGW = "https://gateway.polymarket.us"

def http(url, data=None, timeout=12):
    body = json.dumps(data).encode() if data is not None else None
    r = urllib.request.Request(url, data=body, headers=UA)
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read())

def fee_per_share(p): return FEE_RATE * (p * (1 - p)) ** FEE_EXP

def now_ct(): return dt.datetime.now(CT)
def day_tag(): return now_ct().strftime("%Y%m%d")

def jappend(path, obj):
    with open(path, "a") as f: f.write(json.dumps(obj, separators=(",", ":")) + "\n")

def norm_levels(lv, asc):
    out = [(round(float(x["price"]), 4), float(x["size"])) for x in (lv or [])]
    out.sort(key=lambda t: t[0], reverse=not asc)
    return out

def walk(asks, n):
    """buy n shares walking asks (sorted asc). returns (cost, fee, worst_price, filled)"""
    cost = fee = 0.0; rem = n; worst = None
    for p, s in asks:
        if rem <= 1e-9: break
        q = min(s, rem); cost += q * p; fee += q * fee_per_share(p); rem -= q; worst = p
    return cost, fee, worst, n - rem

def avail_at_or_below(asks, limit):
    return sum(s for p, s in asks if p <= limit + 1e-9)

def load_state():
    if os.path.exists(STATE):
        try: return json.load(open(STATE))
        except Exception: pass
    return {"pending": [], "traded": {}, "last_snap": {}, "n_trades": 0}

def save_state(st):
    tmp = STATE + ".tmp"; json.dump(st, open(tmp, "w")); os.replace(tmp, STATE)

META = {}  # slug -> meta
def get_meta(slug):
    m = META.get(slug)
    if m and (m.get("ok") or time.time() - m["t"] < 30): return m if m.get("ok") else None
    try:
        ev = http(f"{GAMMA}/events?slug={slug}")
        if not ev: META[slug] = {"ok": False, "t": time.time()}; return None
        mk = ev[0]["markets"][0]; toks = json.loads(mk["clobTokenIds"]); outs = json.loads(mk["outcomes"])
        META[slug] = {"ok": True, "t": time.time(), "slug": slug, "cond": mk["conditionId"], "up": toks[outs.index("Up")],
                      "dn": toks[outs.index("Down")], "end": mk["endDate"], "fee": mk.get("feeSchedule"),
                      "min": mk.get("orderMinSize"), "tick": mk.get("orderPriceMinTickSize")}
        return META[slug]
    except Exception:
        META[slug] = {"ok": False, "t": time.time()}; return None

def target_slugs(now):
    out = []
    for h, sec in (("5m", 300), ("15m", 900)):
        st = int(now) - int(now) % sec
        for k in (0, 1): out.append((f"btc-updown-{h}-{st + k * sec}", h, st + k * sec, sec))
    return out

def top(levels): return levels[0] if levels else (None, 0.0)

def process_market(st, now, slug, h, start, sec, books, m):
    ub, db = books.get(m["up"]), books.get(m["dn"])
    if ub is None or db is None: return
    ua, ubid = norm_levels(ub.get("asks"), True), norm_levels(ub.get("bids"), False)
    da, dbid = norm_levels(db.get("asks"), True), norm_levels(db.get("bids"), False)
    uap, uas = top(ua); dap, das = top(da); ubp, ubs = top(ubid); dbp, dbs = top(dbid)
    end = start + sec
    snap = {"t": round(now, 2), "slug": slug, "h": h, "to_start": round(start - now, 1), "to_end": round(end - now, 1),
            "ua": uap, "uas": uas, "da": dap, "das": das, "ub": ubp, "ubs": ubs, "db": dbp, "dbs": dbs}
    if uap is not None and dap is not None:
        s = uap + dap
        net = 1 - s - fee_per_share(uap) - fee_per_share(dap)
        snap.update(sum=round(s, 4), gross=round(1 - s, 4), net=round(net, 5), exec_sz=min(uas, das))
    if ubp is not None and dbp is not None:
        snap["bid_sum"] = round(ubp + dbp, 4)
        snap["mirror_ok"] = (uap is None or dbp is None or abs((1 - dbp) - uap) < 0.0051) and (dap is None or ubp is None or abs((1 - ubp) - dap) < 0.0051)
    jappend(os.path.join(DATA, f"snapshots-{day_tag()}.jsonl"), snap)

    prev = st["last_snap"].get(slug)
    # --- resolve one-leg test for trades opened at previous snapshot of this market
    for tr in st["pending"]:
        if tr["slug"] == slug and tr.get("next_checked") is False:
            tr["next_checked"] = True
            tr["next_t"] = round(now, 2)
            tr["next_up_avail"] = avail_at_or_below(ua, tr["up_limit"])
            tr["next_dn_avail"] = avail_at_or_below(da, tr["dn_limit"])
            tr["up_filled_B"] = tr["next_up_avail"] + 1e-9 >= tr["shares"]
            tr["dn_filled_B"] = tr["next_dn_avail"] + 1e-9 >= tr["shares"]
            tr["next_sum"] = snap.get("sum")
    # --- entry
    if uap is None or dap is None or to_skip(now, start, end): 
        st["last_snap"][slug] = {"t": now}; return
    for model in ("net", "gross"):
        key = f"{slug}|{model}"
        if key in st["traded"]: continue
        edge_top = snap["net"] if model == "net" else snap["gross"]
        if edge_top < MIN_EDGE - 1e-9: continue
        fps = (lambda p: fee_per_share(p)) if model == "net" else (lambda p: 0.0)
        n = STAKE / (uap + dap + fps(uap) + fps(dap))
        n = math.floor(min(n, sum(s for _, s in ua), sum(s for _, s in da)) * 100) / 100
        def tot(n_):
            cu, fu, wu, fu_n = walk(ua, n_); cd, fd, wd, fd_n = walk(da, n_)
            f = (fu + fd) if model == "net" else 0.0
            tot.fu, tot.fd = (fu, fd) if model == "net" else (0.0, 0.0)
            return cu, cd, f, wu, wd, fu_n, fd_n
        while n >= MIN_SHARES:
            cu, cd, f, wu, wd, a, b = tot(n)
            if cu + cd + f <= STAKE + 1e-9 and a >= n - 1e-9 and b >= n - 1e-9: break
            n = round(n - 0.01, 2)
        rec_base = {"ev": "skip_depth", "model": model, "slug": slug, "t": round(now, 2), "top_edge": edge_top, "ua": uap, "da": dap}
        if n < MIN_SHARES:
            jappend(os.path.join(DATA, "trades.jsonl"), rec_base); st["traded"][key] = 1; continue
        cu, cd, f, wu, wd, a, b = tot(n)
        cost = cu + cd + f
        walked_edge = (n - cost) / n
        if walked_edge < MIN_EDGE - 1e-9:
            rec_base.update(ev="skip_walked_edge", walked_edge=round(walked_edge, 5), shares=n)
            jappend(os.path.join(DATA, "trades.jsonl"), rec_base); st["traded"][key] = 1; continue
        st["n_trades"] += 1
        tr = {"ev": "open", "id": st["n_trades"], "model": model, "slug": slug, "h": h, "t": round(now, 2),
              "ts_ct": now_ct().strftime("%Y-%m-%d %H:%M:%S"), "to_end": round(end - now, 1), "shares": n,
              "up_cost": round(cu, 4), "dn_cost": round(cd, 4), "fees": round(f, 4), "cost": round(cost, 4),
              "fee_up": round(tot.fu, 5), "fee_dn": round(tot.fd, 5), "up_limit": wu, "dn_limit": wd, "top_ua": uap, "top_da": dap, "top_edge": edge_top,
              "walked_edge": round(walked_edge, 5), "locked_pnl_A": round(n - cost, 4), "end_epoch": end,
              "next_checked": False}
        st["traded"][key] = 1
        st["pending"].append(tr)
        jappend(os.path.join(DATA, "trades.jsonl"), tr)
    st["last_snap"][slug] = {"t": now}

def to_skip(now, start, end):
    return end - now < 5   # don't open trades in the last 5s (cannot settle sensibly)

def settle_pending(st, now):
    keep = []
    for tr in st["pending"]:
        if now < tr["end_epoch"] + 20:
            keep.append(tr); continue
        if tr.get("last_try") and now - tr["last_try"] < 25: keep.append(tr); continue
        tr["last_try"] = now
        res = None
        try:
            ev = http(f"{GAMMA}/events?slug={tr['slug']}")
            mk = ev[0]["markets"][0]
            op = [float(x) for x in json.loads(mk["outcomePrices"])]
            outs = json.loads(mk["outcomes"])
            if mk.get("closed") and max(op) >= 0.99:
                res = outs[op.index(max(op))]
        except Exception: pass
        if res is None:
            if now - tr["end_epoch"] > 7200:
                jappend(os.path.join(DATA, "trades.jsonl"), {"ev": "settle_failed", "id": tr["id"], "slug": tr["slug"]}); continue
            keep.append(tr); continue
        n = tr["shares"]
        # Model A: both legs fill instantly at the snapshot book -> locked.
        pnl_A = n * 1.0 - tr["cost"]
        # Model B: each leg fills only if still available at next snapshot at <= limit.
        upf = tr.get("up_filled_B"); dnf = tr.get("dn_filled_B")
        if upf is None: upf = dnf = None
        pnl_B = None; legs_B = None
        if upf is not None:
            fees_up = tr["fee_up"]; fees_dn = tr["fee_dn"]
            pnl_B = 0.0
            if upf: pnl_B += (n if res == "Up" else 0) - tr["up_cost"] - fees_up
            if dnf: pnl_B += (n if res == "Down" else 0) - tr["dn_cost"] - fees_dn
            legs_B = ("both" if upf and dnf else "up_only" if upf else "down_only" if dnf else "none")
        jappend(os.path.join(DATA, "trades.jsonl"), {"ev": "settle", "id": tr["id"], "model": tr["model"], "slug": tr["slug"],
                "result": res, "shares": n, "cost": tr["cost"], "pnl_A": round(pnl_A, 4), "pnl_B": None if pnl_B is None else round(pnl_B, 4),
                "legs_B": legs_B, "next_sum": tr.get("next_sum"), "next_up_avail": tr.get("next_up_avail"), "next_dn_avail": tr.get("next_dn_avail"),
                "settled_ct": now_ct().strftime("%Y-%m-%d %H:%M:%S")})
    st["pending"] = keep

US_N = 0
def us_check(now):
    st5 = int(now) - int(now) % 300
    slug = "cpc-btc-updown-5m-" + dt.datetime.fromtimestamp(st5, dt.timezone.utc).strftime("%Y-%m-%d-%H%Mz")
    rec = {"t": round(now, 1), "slug": slug}
    try:
        m = http(f"{USGW}/v1/market/slug/{slug}"); m = m.get("market", m); rec["status"] = m.get("status")
    except Exception as e: rec["status"] = f"err:{e}"[:60]
    try:
        b = http(f"{USGW}/v1/markets/{slug}/bbo"); rec["bbo"] = b
    except urllib.error.HTTPError as e: rec["bbo"] = f"http{e.code}"
    except Exception as e: rec["bbo"] = f"err:{e}"[:60]
    jappend(os.path.join(DATA, "us-check.jsonl"), rec)

def summarize():
    try:
        subprocess.run(["nice", "-n", "15", sys.executable, os.path.join(BASE, "summarize.py"), "--day", day_tag(), "--write"], timeout=120)
    except Exception: pass

def main():
    os.makedirs(DATA, exist_ok=True); os.makedirs(SUMM, exist_ok=True)
    if os.path.exists(PIDFILE):
        try:
            os.kill(int(open(PIDFILE).read()), 0); print("already running"); return
        except Exception: pass
    open(PIDFILE, "w").write(str(os.getpid()))
    stop = [False]; signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
    st = load_state(); cyc = 0; last_sum = 0; last_day = day_tag(); errs = 0
    while not stop[0]:
        t0 = time.time()
        try:
            slugs = target_slugs(t0); metas = []
            for slug, h, start, sec in slugs:
                m = get_meta(slug)
                if m: metas.append((slug, h, start, sec, m))
            if metas:
                q = []
                for *_, m in metas: q += [{"token_id": m["up"]}, {"token_id": m["dn"]}]
                bl = http(f"{CLOB}/books", q)
                books = {b["asset_id"]: b for b in bl}
                for slug, h, start, sec, m in metas: process_market(st, t0, slug, h, start, sec, books, m)
            settle_pending(st, t0)
            if cyc % 10 == 0: us_check(t0)
            save_state(st); errs = 0
            if day_tag() != last_day or time.time() - last_sum > 900:
                summarize(); last_sum = time.time()
                if day_tag() != last_day:
                    st["traded"] = {k: v for k, v in st["traded"].items() if k.split("|")[0].split("-")[-1].isdigit() and int(k.split("|")[0].split("-")[-1]) > time.time() - 7200}
                    last_day = day_tag()
        except Exception as e:
            errs += 1; jappend(os.path.join(DATA, "errors.log.jsonl"), {"t": time.time(), "err": repr(e)[:200]})
            time.sleep(min(60, 2 * errs))
        cyc += 1
        time.sleep(max(0.5, INTERVAL - (time.time() - t0)))
    save_state(st); os.remove(PIDFILE)

if __name__ == "__main__": main()
