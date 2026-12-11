"""Exercise every tool over real stdio MCP against live data."""
import asyncio, json, os, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(command="uv", args=["run", "--directory", os.path.dirname(os.path.abspath(__file__)), "server.py"])
    fails = 0
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            print("TOOLS:", tools)
            banned = [t for t in tools if any(b in t for b in ("order_place", "place", "cancel", "wallet", "deposit", "trade", "withdraw"))]
            assert not banned, banned
            async def call(name, **a):
                nonlocal fails
                res = await s.call_tool(name, a)
                txt = res.content[0].text if res.content else ""
                try: d = json.loads(txt)
                except Exception: d = {"raw": txt}
                ok = not res.isError and "error" not in d
                fails += 0 if ok else 1
                print(f"\n=== {name}({a}) -> {'OK' if ok else 'FAIL'} ({len(txt)} chars)")
                print(txt[:1200])
                return d
            sr = await call("search_markets", query="bitcoin", limit=3)
            slug = sr["events"][0]["markets"][0]["slug"]; ev = sr["events"][0]["slug"]
            mid = sr["events"][0]["markets"][0]["id"]
            await call("get_market", slug_or_id=slug)
            await call("get_market", slug_or_id=mid)
            await call("get_event", slug_or_id=ev, max_markets=3)
            await call("list_markets", category="crypto", limit=3)
            await call("list_markets", kind="markets", category="politics", order_by="endDate", limit=3)
            await call("get_prices", slug_or_id=slug)
            await call("get_order_book", slug=slug, depth=3)
            await call("price_history", slug=slug, interval="1W", max_points=5)
            await call("paper_ledger", mark_to_market=True)
            # error path
            res = await s.call_tool("get_market", {"slug_or_id": "no-such-market-xyz"})
            print("\n=== error path:", res.content[0].text)
    print("\nFAILS:", fails); sys.exit(1 if fails else 0)

asyncio.run(main())
