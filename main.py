import asyncio
import aiohttp
import html
import importlib
import itertools
import sys
import time
from datetime import datetime

# =====================================================================
# --- Dynamic Configuration Loader ---
# =====================================================================
config_name = sys.argv[1] if len(sys.argv) > 1 else "config"
if config_name.endswith(".py"):
    config_name = config_name[:-3]

try:
    config = importlib.import_module(config_name)
    print(f"⚙️ Loaded configuration: {config_name}.py", flush=True)
except ImportError:
    print(f"⚠️ Error: '{config_name}.py' not found!", flush=True)
    sys.exit(1)

# Wallet & Bot Configuration
TARGET_WALLETS = config.TARGET_WALLETS
POLL_INTERVAL = getattr(config, "POLL_INTERVAL", 5)
TELEGRAM_BOT_TOKEN = config.TELEGRAM_BOT_TOKEN
TELEGRAM_CHAT_ID = config.TELEGRAM_CHAT_ID
DEBUG = getattr(config, "DEBUG", False)

# Official Phoenix Program IDs on Solana Mainnet
PHOENIX_PROGRAMS = {
    "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY": "Phoenix Spot 🦅",
    "EtrnLzgbS7nMMy5fbD42kXiUzGg8XQzJ972Xtk1cjWih": "Phoenix Eternal (Perps) ⚡",
}

# Helius (Primary) + Backup Public RPCs (Auto-failover)
HELIUS_API_KEYS = getattr(config, "HELIUS_API_KEYS", [])
if not HELIUS_API_KEYS and getattr(config, "HELIUS_API_KEY", None):
    HELIUS_API_KEYS = [config.HELIUS_API_KEY]

helius_urls = [
    f"https://mainnet.helius-rpc.com/?api-key={str(k).strip()}"
    for k in HELIUS_API_KEYS
    if k and "your" not in str(k).lower()
]

backup_rpcs = getattr(
    config,
    "RPC_URLS",
    [
        "https://api.mainnet-beta.solana.com",
        "https://solana-rpc.publicnode.com",
        "https://rpc.ankr.com/solana",
    ],
)
backup_rpcs = [url.strip() for url in backup_rpcs if url and url.strip() not in helius_urls]
helius_cycle = itertools.cycle(helius_urls) if helius_urls else None

last_warn = {}


def warn_throttled(key: str, msg: str, interval: int = 15):
    """Prevents log flooding by printing repeated warnings at most once per interval."""
    now = time.time()
    if now - last_warn.get(key, 0) >= interval:
        last_warn[key] = now
        print(msg, flush=True)


def build_rpc_order() -> list[str]:
    """Tries rotated Helius keys first, then falls back to public backup RPCs."""
    ordered = []
    if helius_cycle:
        first = next(helius_cycle)
        ordered.append(first)
        ordered.extend(u for u in helius_urls if u != first)
    ordered.extend(backup_rpcs)
    return ordered


async def send_telegram_alert(session: aiohttp.ClientSession, message: str, label: str = ""):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Telegram credentials missing in config!", flush=True)
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with session.post(url, json=payload, timeout=timeout) as resp:
            if resp.status == 200:
                if label:
                    print(f"⚡ Alert sent {label}", flush=True)
                return True
            err_body = await resp.text()
            print(f"❌ Telegram API Error ({resp.status}): {err_body}", flush=True)
            return False
    except Exception as e:
        print(f"❌ Telegram Request Exception: {e}", flush=True)
        return False


async def fetch_rpc(session: aiohttp.ClientSession, method: str, params: list):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    timeout = aiohttp.ClientTimeout(total=10)

    for rpc_url in build_rpc_order():
        short_url = rpc_url.split("?")[0]
        try:
            async with session.post(rpc_url, json=payload, timeout=timeout) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if "result" in data and data["result"] is not None:
                        return data["result"]
                    if "error" in data:
                        warn_throttled(
                            f"rpc_err_{short_url}",
                            f"⚠️ RPC error ({short_url}): {data['error']}",
                        )
                elif resp.status == 429:
                    warn_throttled(
                        "429",
                        f"⏳ RPC rate limit (429) on {short_url}. Switching...",
                    )
                else:
                    warn_throttled(
                        f"http_{resp.status}",
                        f"⚠️ HTTP {resp.status} from {short_url}",
                    )
        except Exception as e:
            warn_throttled(
                f"exc_{short_url}",
                f"⚠️ RPC exception ({short_url}): {e}",
            )
    return None


async def fetch_tx_with_retry(session: aiohttp.ClientSession, sig: str, retries: int = 3):
    """Fetches transaction details with v1 support and short retries for indexing delay."""
    params = [
        sig,
        {
            "encoding": "jsonParsed",
            "maxSupportedTransactionVersion": 1,
            "commitment": "confirmed",
        },
    ]
    for attempt in range(retries):
        tx_info = await fetch_rpc(session, "getTransaction", params)
        if tx_info is not None:
            return tx_info
        if attempt < retries - 1:
            await asyncio.sleep(1.5)
    return None


def get_phoenix_type(tx_info: dict):
    """Detects Phoenix Spot or Eternal across accountKeys, ALTs, and CPI logs."""
    if not tx_info:
        return None
    try:
        # 1. Static accountKeys
        message = tx_info.get("transaction", {}).get("message", {})
        for acc in message.get("accountKeys", []):
            pubkey = acc.get("pubkey") if isinstance(acc, dict) else acc
            if pubkey in PHOENIX_PROGRAMS:
                return PHOENIX_PROGRAMS[pubkey]

        # 2. Versioned Transaction Address Lookup Tables (loadedAddresses)
        meta = tx_info.get("meta") or {}
        loaded = meta.get("loadedAddresses") or {}
        for key in loaded.get("writable", []) + loaded.get("readonly", []):
            if key in PHOENIX_PROGRAMS:
                return PHOENIX_PROGRAMS[key]

        # 3. Transaction logMessages (catches CPI / router calls)
        for line in meta.get("logMessages") or []:
            for prog_id, label in PHOENIX_PROGRAMS.items():
                if prog_id in line:
                    return label
    except Exception as e:
        print(f"⚠️ Parse error in get_phoenix_type: {e}", flush=True)
    return None


def quick_detect_action(logs: list) -> str:
    """Parses transaction logs to determine the action type."""
    if not logs:
        return "⚡ معامله / مدیریت سفارش"
    logs_str = " ".join(logs).lower()
    if "placelimit" in logs_str or "place_limit" in logs_str:
        return "📥 ثبت سفارش لیمیت (Limit Order)"
    if "placemarket" in logs_str or "place_market" in logs_str or "swap" in logs_str:
        return "⚡ معامله مارکت (Market Order)"
    if "cancel" in logs_str:
        return "❌ لغو سفارش (Cancel Order)"
    return "⚡ معامله / مدیریت سفارش"


def mark_seen(seen_map: dict, sig: str):
    seen_map[sig] = True
    while len(seen_map) > 200:
        seen_map.pop(next(iter(seen_map)))


async def monitor_wallet(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    addr: str,
    name: str,
    seen_sigs: dict,
    last_time: dict,
    fail_counts: dict,
    stats: dict,
):
    async with sem:
        await asyncio.sleep(0.15)
        sigs = await fetch_rpc(
            session,
            "getSignaturesForAddress",
            [addr, {"limit": 20, "commitment": "confirmed"}],
        )

    if sigs is None:
        stats["rpc_fail"] += 1
        return
    stats["ok"] += 1

    if addr not in seen_sigs:
        seen_sigs[addr] = {s["signature"]: True for s in sigs}
        last_time[addr] = max((s.get("blockTime") or 0 for s in sigs), default=int(time.time()) - 30)
        print(f"✅ Monitoring active for [{name}]", flush=True)
        return

    new_sigs = []
    for s in sigs:
        sig = s["signature"]
        bt = s.get("blockTime")
        if sig in seen_sigs[addr]:
            continue
        if sig not in fail_counts and bt is not None and bt < last_time[addr]:
            continue
        new_sigs.append(s)

    if not new_sigs:
        return

    stats["new_tx"] += len(new_sigs)
    for s in reversed(new_sigs):
        sig = s["signature"]
        bt = s.get("blockTime")
        print(f"🔎 New tx [{name}]: {sig[:10]}...", flush=True)

        async with sem:
            tx_info = await fetch_tx_with_retry(session, sig)

        if not tx_info:
            fail_counts[sig] = fail_counts.get(sig, 0) + 1
            print(f"⚠️ Fetch failed ({fail_counts[sig]}/5) [{name}]: {sig[:10]}", flush=True)
            if fail_counts[sig] >= 5:
                fail_counts.pop(sig, None)
                mark_seen(seen_sigs[addr], sig)
            continue

        fail_counts.pop(sig, None)
        mark_seen(seen_sigs[addr], sig)
        if bt is not None and bt > last_time[addr]:
            last_time[addr] = bt

        phoenix_type = get_phoenix_type(tx_info)
        if not phoenix_type:
            if DEBUG:
                logs = (tx_info.get("meta") or {}).get("logMessages") or []
                progs = sorted(
                    {
                        line.split()[1]
                        for line in logs
                        if line.startswith("Program ") and " invoke " in line
                    }
                )
                print(f"ℹ️ Skipped non-Phoenix [{name}] {sig[:10]} | {progs}", flush=True)
            continue

        stats["phoenix"] += 1
        time_str = datetime.fromtimestamp(bt).strftime("%Y-%m-%d %H:%M:%S") if bt else "Unknown"
        status = "❌ Failed" if s.get("err") else "✅ Success"
        raw_logs = (tx_info.get("meta") or {}).get("logMessages") or []
        action_type = quick_detect_action(raw_logs)
        safe_name = html.escape(str(name))
        pf_url = f"https://www.phoenix.trade/portfolio?ghost={addr}"

        alert_text = (
            f"🦅 <b>تراکنش جدید Phoenix ثبت شد!</b>\n\n"
            f"🏷 <b>نام ولت:</b> {safe_name}\n"
            f"🏢 <b>بخش:</b> {phoenix_type}\n"
            f"👤 <b>آدرس:</b> <code>{addr[:6]}...{addr[-4:]}</code>\n"
            f"📌 <b>نوع دستور:</b> {action_type}\n"
            f"📊 <b>وضعیت:</b> {status}\n"
            f"⏰ <b>زمان:</b> {time_str}\n\n"
            f"💡 <i>جهت مشاهده جزئیات پوزیشن و پورتفولیو:</i>\n"
            f"🔗 <a href='https://solscan.io/tx/{sig}'>مشاهده تراکنش در Solscan</a>\n"
            f"🦅 <a href='{pf_url}'>مشاهده پورتفولیو زنده در Phoenix</a>"
        )
        await send_telegram_alert(
            session,
            alert_text,
            label=f"[{phoenix_type}] for {name}: {sig[:8]}",
        )


async def main():
    print(f"🚀 Phoenix Tracker Active using [{config_name}.py]...", flush=True)
    print(f"🔌 Loaded {len(helius_urls)} Helius key(s) and {len(backup_rpcs)} backup RPC(s).", flush=True)
    seen_sigs = {}
    last_time = {}
    fail_counts = {}
    sem = asyncio.Semaphore(3)
    stats = {"ok": 0, "rpc_fail": 0, "new_tx": 0, "phoenix": 0}
    last_hb = time.time()
    polls = 0

    async with aiohttp.ClientSession() as session:
        await send_telegram_alert(
            session,
            f"🚀 <b>Phoenix Multi-Wallet Tracker Active ({html.escape(config_name)}.py).</b>",
            label="(Startup message)",
        )

        while True:
            start = time.time()
            polls += 1
            tasks = [
                monitor_wallet(session, sem, addr, name, seen_sigs, last_time, fail_counts, stats)
                for addr, name in TARGET_WALLETS.items()
            ]
            await asyncio.gather(*tasks)

            now = time.time()
            if now - last_hb >= 30:
                print(
                    f"💓 Alive | polls={polls} | ok={stats['ok']} | rpc_fail={stats['rpc_fail']} "
                    f"| new_tx={stats['new_tx']} | phoenix={stats['phoenix']}",
                    flush=True,
                )
                stats = {"ok": 0, "rpc_fail": 0, "new_tx": 0, "phoenix": 0}
                polls = 0
                last_hb = now

            elapsed = time.time() - start
            await asyncio.sleep(max(0.5, POLL_INTERVAL - elapsed))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBot Stopped.", flush=True)
