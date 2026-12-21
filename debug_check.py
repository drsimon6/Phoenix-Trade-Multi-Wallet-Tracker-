cd Phoenix-Trade-Multi-Wallet-Tracker-
cat << 'EOF' > debug_check.py
import asyncio, aiohttp, config

PHOENIX_PROGRAMS = {
    "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY": "Phoenix Spot",
    "EtrnLzgbS7nMMy5fbD42kXiUzGg8XQzJ972Xtk1cjWih": "Phoenix Eternal",
}

async def test():
    keys = getattr(config, "HELIUS_API_KEYS", [])
    if not keys and getattr(config, "HELIUS_API_KEY", None):
        keys = [config.HELIUS_API_KEY]
    urls = [(f"Helius({str(k)[:6]}...)", f"https://mainnet.helius-rpc.com/?api-key={k}") for k in keys]
    for u in getattr(config, "RPC_URLS", []):
        urls.append((u, u))

    working_rpc = None
    async with aiohttp.ClientSession() as s:
        print("=== 1. Testing RPCs ===")
        for name, url in urls:
            try:
                async with s.post(url, json={"jsonrpc":"2.0","id":1,"method":"getSlot"}, timeout=8) as r:
                    txt = await r.text()
                    print(f"{name} -> HTTP {r.status} | {txt[:120]}")
                    if r.status == 200 and '"result"' in txt and not working_rpc:
                        working_rpc = url
            except Exception as e:
                print(f"{name} -> ERROR: {e}")

        if not working_rpc:
            print("\n❌ No working RPC found!")
            return

        print("\n=== 2. Checking Latest Tx per Wallet ===")
        for addr, label in config.TARGET_WALLETS.items():
            await asyncio.sleep(0.4)
            async with s.post(working_rpc, json={"jsonrpc":"2.0","id":1,"method":"getSignaturesForAddress","params":[addr,{"limit":2}]}, timeout=10) as r:
                res = await r.json()
                sigs = res.get("result") or []
            if not sigs:
                print(f"[{label}] No signatures found | raw={str(res)[:100]}")
                continue
            sig = sigs[0]["signature"]
            await asyncio.sleep(0.4)
            async with s.post(working_rpc, json={"jsonrpc":"2.0","id":1,"method":"getTransaction","params":[sig,{"encoding":"jsonParsed","maxSupportedTransactionVersion":0}]}, timeout=10) as r:
                tx_res = await r.json()
                tx = tx_res.get("result")
            if not tx:
                print(f"[{label}] sig={sig[:10]}... -> getTransaction FAILED: {str(tx_res)[:120]}")
                continue
            logs = (tx.get("meta") or {}).get("logMessages") or []
            progs = sorted({l.split()[1] for l in logs if l.startswith("Program ") and " invoke " in l})
            matched = [PHOENIX_PROGRAMS[p] for p in progs if p in PHOENIX_PROGRAMS]
            print(f"[{label}] last_tx={sig[:10]}... | matched={matched} | programs={progs}")

asyncio.run(test())
EOF
source .venv/bin/activate
python3 debug_check.py
