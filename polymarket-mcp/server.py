#!/usr/bin/env python3
"""Polymarket US read-only MCP server (stdio).

Uses only the public, unauthenticated Polymarket US gateway
(https://gateway.polymarket.us, CFTC-regulated US exchange). No API keys,
no orders, no cancels, no wallet, no deposits. Also reads the local paper
ledger in ./paper_ledger/data (pretend money only; override with PM_PAPER_DIR).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

GATEWAY = "https://gateway.polymarket.us"
GAMMA = "https://gamma-api.polymarket.com"  # only used to mark paper positions (they track polymarket.com markets)
TIMEOUT = httpx.Timeout(15.0, connect=8.0)
MAX_LIMIT = 50
MAX_DESC = 400
PAPER_DIR = Path(os.environ.get("PM_PAPER_DIR", str(Path(__file__).resolve().parent / "paper_ledger" / "data")))
INTERVALS = {  # fixedInterval -> documented fidelity (minutes)
    "1H": ("INTERVAL_1H", 1), "6H": ("INTERVAL_6H", 1), "1D": ("INTERVAL_1D", 5),
    "1W": ("INTERVAL_1W", 180), "1M": ("INTERVAL_1M", 180), "ALL": ("INTERVAL_ALL", 180),
    "LIVE": ("INTERVAL_LIVE", 1),
}

mcp = FastMCP("polymarket-us")
_client = httpx.Client(timeout=TIMEOUT, headers={"User-Agent": "polymarket-us-mcp/0.1 (read-only)"})


class ApiError(Exception):
    pass


def _get(path: str, params: Any = None, base: str = GATEWAY) -> Any:
    """GET only. This server never sends POST/PUT/DELETE."""
    url = base + path
    try:
        r = _client.get(url, params=params)
    except httpx.TimeoutException:
        raise ApiError(f"Timed out reaching {base}. Try again in a moment.")
    except httpx.HTTPError as e:
        raise ApiError(f"Network error reaching {base}: {e.__class__.__name__}")
    if r.status_code == 404:
        raise ApiError("Not found. Check the slug or id (use search_markets to find valid slugs).")
    if r.status_code == 429:
        raise ApiError("Rate limited by Polymarket US (public limit ~20 req/s). Wait a few seconds.")
    if r.status_code >= 400:
        msg = r.text[:200]
        try:
            msg = r.json().get("message", msg)
        except Exception:
            pass
        raise ApiError(f"Polymarket US returned HTTP {r.status_code}: {msg}")
    try:
        return r.json()
    except ValueError:
        raise ApiError("Polymarket US returned a non-JSON response.")


def _err(e: Exception) -> dict:
    return {"error": str(e) if isinstance(e, ApiError) else f"Unexpected error: {e.__class__.__name__}: {e}"}


def _clamp(n: int, lo: int = 1, hi: int = MAX_LIMIT) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 10
    return max(lo, min(hi, n))


def _px(q: Any) -> float | None:
    if isinstance(q, dict):
        q = q.get("value")
    try:
        return None if q in (None, "") else round(float(q), 4)
    except (TypeError, ValueError):
        return None


def _jsonlist(s: Any) -> list:
    if isinstance(s, list):
        return s
    try:
        return json.loads(s) if s else []
    except (TypeError, ValueError):
        return []


def _short(text: Any, n: int = MAX_DESC) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _market_summary(m: dict, full: bool = False) -> dict:
    # NOTE: on Polymarket US, `outcomes` and `outcomePrices` are NOT index-aligned
    # (verified: outcomes ["No","Yes"] with outcomePrices [yes, no]). Use marketSides instead.
    side_prices = {}
    for sd in m.get("marketSides") or []:
        label = sd.get("description") or ("Yes" if sd.get("long") else "No")
        side_prices[str(label)] = _px(sd.get("price") or sd.get("quote"))
    out = {
        "id": m.get("id"),
        "slug": m.get("slug"),
        "question": m.get("question"),
        "title": m.get("title") or m.get("titleShort"),
        "subtitle": m.get("subtitle"),
        "category": m.get("category"),
        "status": m.get("status"),
        "active": m.get("active"),
        "closed": m.get("closed"),
        "endDate": m.get("endDate"),
        "sidePrices": side_prices or None,
        "bestBid": _px(m.get("bestBidQuote")),
        "bestAsk": _px(m.get("bestAskQuote")),
        "url": f"https://polymarket.us/market/{m.get('slug')}" if m.get("slug") else None,
    }
    if full:
        out.update({
            "description": _short(m.get("description"), 1500),
            "marketType": m.get("marketType"),
            "sportsMarketType": m.get("sportsMarketType"),
            "tickSize": m.get("orderPriceMinTickSize"),
            "minimumTradeQty": m.get("minimumTradeQty"),
            "sides": [
                {"description": s.get("description"), "long": s.get("long"), "price": _px(s.get("price")),
                 "team": (s.get("team") or {}).get("name"), "tradable": s.get("tradable")}
                for s in (m.get("marketSides") or [])
            ],
            "contractTermsUrl": m.get("contractTermsUrl"),
            "tags": [t.get("slug") or t.get("label") for t in (m.get("tags") or []) if isinstance(t, dict)][:10],
        })
    return {k: v for k, v in out.items() if v not in (None, [], {})}


def _event_summary(e: dict, max_markets: int = 10) -> dict:
    mk = e.get("markets") or []
    return {k: v for k, v in {
        "id": e.get("id"),
        "slug": e.get("slug"),
        "title": e.get("title"),
        "category": e.get("category"),
        "active": e.get("active"),
        "closed": e.get("closed"),
        "endDate": e.get("endDate"),
        "seriesSlug": e.get("seriesSlug"),
        "marketCount": len(mk),
        "markets": [_market_summary(m) for m in mk[:max_markets]],
        "marketsTruncated": len(mk) > max_markets or None,
        "url": f"https://polymarket.us/event/{e.get('slug')}" if e.get("slug") else None,
    }.items() if v not in (None, [], {})}


def _resolve_market(slug_or_id: str) -> dict:
    key = str(slug_or_id).strip()
    if not key:
        raise ApiError("Give a market slug or numeric id.")
    path = f"/v1/market/id/{key}" if key.isdigit() else f"/v1/market/slug/{key}"
    return _get(path).get("market") or {}


# ----------------------------------------------------------------- tools
@mcp.tool()
def search_markets(query: str, limit: int = 10, include_closed: bool = False) -> dict:
    """Full-text search of Polymarket US events and their markets (e.g. "bitcoin", "fed rate", "chiefs").

    Returns up to `limit` events (max 50), each with up to 10 markets showing slug, question,
    side prices (Yes/No) and best bid/ask. Use a market `slug` with get_market / get_prices /
    get_order_book / price_history. Read-only public data, no account needed.
    """
    try:
        params: dict = {"query": query, "limit": _clamp(limit)}
        if not include_closed:
            params["status"] = "open"
        d = _get("/v1/search", params)
        events = d.get("events") or []
        return {"query": query, "count": len(events), "events": [_event_summary(e) for e in events[: _clamp(limit)]]}
    except Exception as e:
        return _err(e)


@mcp.tool()
def get_market(slug_or_id: str) -> dict:
    """Get one Polymarket US market by slug (e.g. "cpc-btc-150k-12-31-2026") or numeric id.

    Returns question, description, status, outcome prices, best bid/ask, sides, tick size,
    and end date. Read-only.
    """
    try:
        return _market_summary(_resolve_market(slug_or_id), full=True)
    except Exception as e:
        return _err(e)


@mcp.tool()
def get_event(slug_or_id: str, max_markets: int = 25) -> dict:
    """Get one Polymarket US event (a group of related markets) by event slug (e.g. "btc-100k") or numeric id.

    Returns the event and up to `max_markets` (max 50) of its markets with prices. Read-only.
    """
    try:
        key = str(slug_or_id).strip()
        path = f"/v1/events/{key}" if key.isdigit() else f"/v1/events/slug/{key}"
        ev = _get(path).get("event") or {}
        out = _event_summary(ev, _clamp(max_markets))
        out["description"] = _short(ev.get("description"), 800)
        return out
    except Exception as e:
        return _err(e)


@mcp.tool()
def list_markets(category: str = "", kind: str = "events", order_by: str = "volume",
                 limit: int = 10, offset: int = 0) -> dict:
    """List active (open) Polymarket US events or markets, optionally filtered by category.

    category: e.g. "sports", "politics", "crypto", "economics", "culture", "weather",
      "commodities", "financials" (comma-separate several; blank = all).
    kind: "events" (grouped, default) or "markets" (individual contracts).
    order_by: "volume" (trending, default), "endDate" (closing soonest first), or "createdAt" (newest).
    limit max 50; use offset to page. Read-only.
    """
    try:
        kind = "markets" if kind.strip().lower().startswith("market") else "events"
        ob = order_by.strip()
        field = {"volume": "volumeNum" if kind == "markets" else "volume",
                 "enddate": "endDate", "createdat": "createdAt"}.get(ob.lower(), ob or "volume")
        direction = "asc" if field == "endDate" else "desc"
        params: list = [("limit", _clamp(limit)), ("offset", max(0, int(offset or 0))),
                        ("active", "true"), ("closed", "false"), ("archived", "false"),
                        ("orderBy", field), ("orderDirection", direction)]
        for c in [c.strip().lower() for c in category.split(",") if c.strip()]:
            params.append(("categories", c))
        d = _get(f"/v1/{kind}", params)
        items = d.get(kind) or []
        conv = _market_summary if kind == "markets" else (lambda e: _event_summary(e, 5))
        return {"kind": kind, "category": category or "all", "orderBy": field, "count": len(items),
                "offset": int(offset or 0), "results": [conv(x) for x in items[: _clamp(limit)]]}
    except Exception as e:
        return _err(e)


@mcp.tool()
def get_prices(slug_or_id: str) -> dict:
    """Current prices for a Polymarket US market: Yes/No display prices, best bid/ask on the Yes
    (long) book with depth, last trade, previous settlement/close price, volume and open interest.

    Prices are in USD per contract (0-1; $1 payout). NO-side ask ≈ 1 − Yes best bid. Read-only.
    """
    try:
        key = str(slug_or_id).strip()
        m = _resolve_market(key) if key.isdigit() else None
        slug = m.get("slug") if m else key
        md = _get(f"/v1/markets/{slug}/bbo").get("marketData") or {}
        if m is None:
            try:
                m = _resolve_market(slug)
            except ApiError:
                m = {}
        lps = md.get("lastPriceSample") or {}
        bid, ask = _px(md.get("bestBid")), _px(md.get("bestAsk"))
        out = {
            "slug": slug,
            "question": m.get("question"),
            "title": m.get("title"),
            "state": md.get("state"),
            "yesPrice": _px(lps.get("longPx")) or _px(md.get("currentPx")),
            "noPrice": _px(lps.get("shortPx")),
            "yesBestBid": bid, "yesBestAsk": ask,
            "spread": round(ask - bid, 4) if bid is not None and ask is not None else None,
            "noBestBid": round(1 - ask, 4) if ask is not None else None,
            "noBestAsk": round(1 - bid, 4) if bid is not None else None,
            "bidShares": md.get("bidShares"), "askShares": md.get("askShares"),
            "lastTrade": _px(md.get("lastTradePx")),
            "previousSettlementPx": _px(md.get("settlementPx")),
            "sharesTraded": md.get("sharesTraded"), "openInterest": md.get("openInterest"),
            "asOf": lps.get("ts"),
            "sidePrices": _market_summary(m).get("sidePrices") if m else None,
        }
        return {k: v for k, v in out.items() if v is not None}
    except Exception as e:
        return _err(e)


@mcp.tool()
def get_order_book(slug: str, depth: int = 10) -> dict:
    """Full order book for a Polymarket US market slug (Yes/long side): bids and offers with
    price and quantity (top `depth` levels each, max 50), plus day stats (open/high/low/close,
    shares and notional traded, open interest). Read-only.
    """
    try:
        md = _get(f"/v1/markets/{slug.strip()}/book").get("marketData") or {}
        n = _clamp(depth)
        lvl = lambda xs: [{"price": _px(x.get("px")), "qty": x.get("qty")} for x in (xs or [])[:n]]
        st = md.get("stats") or {}
        return {
            "slug": md.get("marketSlug", slug), "state": md.get("state"), "asOf": md.get("transactTime"),
            "bids": lvl(md.get("bids")), "offers": lvl(md.get("offers")),
            "bidLevels": len(md.get("bids") or []), "offerLevels": len(md.get("offers") or []),
            "stats": {k: (_px(v) if isinstance(v, dict) else v) for k, v in st.items()},
        }
    except Exception as e:
        return _err(e)


@mcp.tool()
def price_history(slug: str, interval: str = "1W", max_points: int = 100) -> dict:
    """Historical Yes/No display prices for one Polymarket US market slug.

    interval: "1H", "6H", "1D", "1W" (default), "1M", "ALL", or "LIVE" (sports: from 15 min
    before start). Returns up to `max_points` (max 500) evenly sampled points, always including
    the latest, with ISO UTC timestamps, plus first/last/min/max of the Yes price. Read-only.
    """
    try:
        key = interval.strip().upper().replace("INTERVAL_", "")
        if key not in INTERVALS:
            return {"error": f"interval must be one of {', '.join(INTERVALS)}"}
        fi, fid = INTERVALS[key]
        hist = _get("/v1/price-history", {"symbol": slug.strip(), "fixedInterval": fi, "fidelity": fid}).get("history") or []
        if not hist:
            return {"slug": slug, "interval": key, "points": [], "note": "No history for this market/interval."}
        cap = max(2, min(500, int(max_points or 100)))
        step = max(1, -(-len(hist) // cap))
        sample = hist[::step]
        if sample[-1] is not hist[-1]:
            sample.append(hist[-1])
        from datetime import datetime, timezone
        ys = [h.get("longPrice") for h in hist if h.get("longPrice") is not None]
        return {
            "slug": slug, "interval": key, "totalPoints": len(hist), "returnedPoints": len(sample),
            "yes": {"first": ys[0], "last": ys[-1], "min": min(ys), "max": max(ys)} if ys else None,
            "points": [{"t": datetime.fromtimestamp(h["timestamp"], timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                        "yes": h.get("longPrice"), "no": h.get("shortPrice")} for h in sample],
        }
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------- paper ledger
def _gamma_mark(market_text: str, side: str) -> dict | None:
    """Best-effort current price for a paper position (positions track polymarket.com markets)."""
    try:
        m = re.search(r"gamma slug ([a-z0-9-]+)", market_text)
        if m:
            arr = _get("/markets", {"slug": m.group(1)}, base=GAMMA)
            gm = arr[0] if arr else None
        else:
            ev = re.search(r"polymarket\.com/event/([a-z0-9-]+)", market_text)
            if not ev:
                return None
            arr = _get("/events", {"slug": ev.group(1)}, base=GAMMA)
            mk = (arr[0].get("markets") if arr else []) or []
            q = market_text.split(" (polymarket.com")[0].strip().lower()
            norm = lambda t: re.sub(r",?\s*2026\b", "", (t or "").strip().lower()).rstrip("?").strip()
            gm = next((x for x in mk if (x.get("question") or "").strip().lower() == q), None) \
                or next((x for x in mk if norm(x.get("question")) == norm(q)), None)
            if gm is None and len(mk) == 1:
                gm = mk[0]
        if not gm:
            return None
        outs = [str(o).lower() for o in _jsonlist(gm.get("outcomes"))]
        prices = _jsonlist(gm.get("outcomePrices"))
        if side.lower() not in outs:
            return None
        return {"price": _px(prices[outs.index(side.lower())]), "closed": gm.get("closed"),
                "source": "gamma-api.polymarket.com (polymarket.com, not Polymarket US)"}
    except Exception:
        return None


@mcp.tool()
def paper_ledger(mark_to_market: bool = True) -> dict:
    """Read the local PAPER prediction-market ledger (pretend money; never real orders) from
    PM_PAPER_DIR (default ./paper_ledger/data; account.json + ledger.jsonl).

    Returns cash, open positions (side, entry price, stake, shares) and settled trades with
    realized P&L. With mark_to_market=true it also looks up each open position's current price
    (these paper positions track polymarket.com markets, priced via the public Gamma API) and
    reports unrealized P&L. Read-only: this tool never writes the ledger.
    """
    try:
        acct_p, led_p = PAPER_DIR / "account.json", PAPER_DIR / "ledger.jsonl"
        if not led_p.exists():
            return {"error": f"Ledger not found at {led_p}"}
        acct = json.loads(acct_p.read_text()) if acct_p.exists() else {}
        rows = []
        for i, line in enumerate(led_p.read_text().splitlines(), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    return {"error": f"Ledger line {i} is not valid JSON"}
        opens = {r["id"]: r for r in rows if r.get("event") == "open"}
        settles = {r["id"]: r for r in rows if r.get("event") == "settle"}
        open_pos, settled = [], []
        unreal = 0.0
        for pid, o in opens.items():
            base = {"id": pid, "market": o.get("market", "").split(" (polymarket.com")[0],
                    "side": o.get("side"), "entryPrice": o.get("price"), "stake": o.get("stake"),
                    "shares": o.get("shares"), "openedCT": o.get("saved_ct")}
            if pid in settles:
                s = settles[pid]
                settled.append({**base, "outcome": s.get("outcome"), "won": s.get("won"),
                                "payout": s.get("payout"), "pnl": s.get("pnl"), "settledCT": s.get("saved_ct")})
            else:
                if mark_to_market:
                    mk = _gamma_mark(o.get("market", ""), o.get("side", ""))
                    if mk and mk.get("price") is not None:
                        val = round(mk["price"] * float(o.get("shares", 0)), 2)
                        base.update({"currentPrice": mk["price"], "marketValue": val,
                                     "unrealizedPnl": round(val - float(o.get("stake", 0)), 2),
                                     "marketClosed": mk.get("closed")})
                        unreal += val - float(o.get("stake", 0))
                    else:
                        base["currentPrice"] = None
                open_pos.append(base)
        realized = round(sum(float(s.get("pnl") or 0) for s in settled), 2)
        return {
            "account": {k: acct.get(k) for k in ("label", "currency", "starting_cash", "cash", "real_orders")},
            "openCount": len(open_pos), "settledCount": len(settled),
            "realizedPnl": realized,
            "unrealizedPnl": round(unreal, 2) if mark_to_market else None,
            "open": open_pos, "settled": settled,
            "note": "Paper only (pretend USD). Positions reference polymarket.com markets; marks come from the public Gamma API.",
        }
    except Exception as e:
        return _err(e)


if __name__ == "__main__":
    mcp.run()
