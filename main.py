import asyncio
import aiohttp
import html
import time
from datetime import datetime
import sys
import itertools
import importlib

# =====================================================================
# --- Dynamic Configuration Loader ---
# =====================================================================
config_name = sys.argv[1] if len(sys.argv) > 1 else "config"
if config_name.endswith(".py"):
    config_name = config_name[:-3]

try:
    config = importlib.import_module(config_name)
    print(f"⚙️ Loaded configuration: {config_name}.py")
except ImportError:
    print(f"\n⚠️ Error: '{config_name}.py' not found!")
    sys.exit(1)

# Wallet & Bot Configuration
TARGET_WALLETS = config.TARGET_WALLETS
POLL_INTERVAL = getattr(config, 'POLL_INTERVAL', 2)
TELEGRAM_BOT_TOKEN = config.TELEGRAM_BOT_TOKEN
TELEGRAM_CHAT_ID = config.TELEGRAM_CHAT_ID
DEBUG = getattr(config, 'DEBUG', False)

# Official Phoenix Program IDs on Solana Mainnet
# نکته: برای Eternal (Perps) در صورت نیاز Program ID دقیق را از Solscan جایگزین کنید
PHOENIX_PROGRAMS = {
    "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY": "Phoenix Spot 🦅",
    "EtrnLzgbS7nMMy5fbD42kXiUzGg8XQzJ972Xtk1cjWih": "Phoenix Eternal (Perps) ⚡",
}

# Helius (Primary) + Backup Public RPCs (Failover only)
HELIUS_API_KEYS = getattr(config, 'HELIUS_API_KEYS', [])
if not HELIUS_API_KEYS and hasattr(config, 'HELIUS_API_KEY') and config.HELIUS_API_KEY:
    HELIUS_API_KEYS = [config.HELIUS_API_KEY]

helius_urls = [
    f"https://mainnet.helius-rpc.com/?api-key={k}"
    for k in HELIUS_API_KEYS
    if k and "your" not in str(k).lower()
]

backup_rpcs = getattr(config, 'RPC_URLS', [
    "https://api.mainnet-beta.solana.com",
    "https://solana-rpc.publicnode.com",
    "https://rpc.ankr.com/solana",
])

# Clean duplicates while keeping Helius strictly ahead of public RPCs
backup_rpcs = [url for url in backup_rpcs if url not in helius_urls]
helius_cycle = itertools.cycle(helius_urls) if helius_urls else None

last_429_warn_time = 0


def build_rpc_attempt_order() -> list[str]:
    """Always try a Helius key first, then other Helius keys, then backup RPCs."""
    ordered = []
    if helius_cycle:
        first = next(helius_cycle)
        ordered.append(first)
        for u in helius_urls:
            if u != first:
                ordered.append(u)
    ordered.extend(backup_rpcs)
    return ordered


async def send_telegram_alert(session: aiohttp.ClientSession, message: str, log_label: str = ""):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("❌ Telegram credentials missing in config!")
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
                if log_label:
                    print(f"⚡ Alert sent {log_label}")
                return True
            err_body = await resp.text()
            print(f"❌ Telegram API Error ({resp.status}): {err_body}")
            return False
    except Exception as e:
        print(f"❌ Telegram Request Exception: {e}")
        return False


async def fetch_rpc(session: aiohttp.ClientSession, method: str, params: list):
    global last_429_warn_time
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    timeout = aiohttp.ClientTimeout(total=10)

    for rpc_url in build_rpc_attempt_order():
        try:
            async with session.post(rpc_url, json=payload, timeout=timeout) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("result") is not None:
                        return data["result"]
                    if "error" in data and DEBUG:
                        print(f"⚠️ RPC error on {rpc_url.split('?')[0]}: {data['error']}")
                elif resp.status == 429:
                    now = time.time()
                    if now - last_429_warn_time > 15:
                        last_429_warn_time = now
                        print("⏳ RPC Rate Limit (429) hit. Trying next RPC...")
                    continue
                elif DEBUG:
                    print(f"⚠️ HTTP {resp.status} from {rpc_url.split('?')[0]}")
        except Exception as e:
            if DEBUG:
                print(f"⚠️ RPC Exception ({rpc_url.split('?')[0]}): {e}")
            continue
    return None


async def fetch_transaction_with_retry(session: aiohttp.ClientSession, sig: str, retries: int = 3):
    """Retries getTransaction briefly in case the node hasn't indexed the tx yet."""
    params = [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}]
    for attempt in range(retries):
        tx_info = await fetch_rpc(session, "getTransaction", params)
        if tx_info is not None:
            return tx_info
        if attempt < retries - 1:
            await asyncio.sleep(1.5)
    return None


def get_phoenix_type(tx_info: dict) -> str | None:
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

        # 3. Transaction logMessages (catches CPI / router calls too)
        for line in meta.get("logMessages") or []:
            for prog_id, label in PHOENIX_PROGRAMS.items():
                if prog_id in line:
                    return label
    except Exception as e:
        if DEBUG:
            print(f"⚠️ Parse error in get_phoenix_type: {e}")
    return None


def quick_detect_action(logs: list) -> str:
    """Parses transaction logs to determine the action type."""
    if not logs:
        return "⚡ معامله / مدیریت سفارش"

    logs_str = " ".join(logs).lower()
    if "placelimit" in logs_str or "place_limit" in logs_str:
        return "📥 ثبت سفارش لیمیت (Limit Order)"
    elif "placemarket" in logs_str or "place_market" in logs_str or "swap" in logs_str:
        return "⚡ معامله مارکت (Market Order)"
    elif "cancel" in logs_str:
        return "❌ لغو سفارش (Cancel Order)"

    return "⚡ معامله / مدیریت سفارش"


async def monitor_wallet(session: aiohttp.ClientSession, wallet_addr: str, wallet_name: str, last_signatures: dict):
    sigs = await fetch_rpc(session, "getSignaturesForAddress", [wallet_addr, {"limit": 20}])
    if not sigs:
        return

    last_sig = last_signatures.get(wallet_addr)
    if last_sig is None:
        last_signatures[wallet_addr] = sigs[0]["signature"]
        print(f"✅ Monitoring active for [{wallet_name}]")
        return

    new_sigs = []
    for sig_info in sigs:
        sig = sig_info["signature"]
        if sig == last_sig:
            break
        new_sigs.append(sig_info)

    if new_sigs:
        last_signatures[wallet_addr] = new_sigs[0]["signature"]

        for sig_info in reversed(new_sigs):
            sig = sig_info["signature"]
            err = sig_info.get("err")
            block_time = sig_info.get("blockTime")

            tx_info = await fetch_transaction_with_retry(session, sig)
            if not tx_info:
                if DEBUG:
                    print(f"⚠️ Could not fetch tx details for {sig[:10]} ({wallet_name})")
                continue

            phoenix_market_type = get_phoenix_type(tx_info)
            if not phoenix_market_type:
                if DEBUG:
                    logs = (tx_info.get("meta") or {}).get("logMessages") or []
                    invoked = [l.split()[1] for l in logs if l.startswith("Program ") and " invoke " in l]
                    print(f"ℹ️ Skipped non-Phoenix tx {sig[:8]} ({wallet_name}) | Programs: {set(invoked)}")
                continue

            time_str = datetime.fromtimestamp(block_time).strftime('%Y-%m-%d %H:%M:%S') if block_time else "Unknown"
            status = "❌ Failed" if err else "✅ Success"

            raw_logs = (tx_info.get("meta") or {}).get("logMessages") or []
            action_type = quick_detect_action(raw_logs)
            safe_wallet_name = html.escape(str(wallet_name))
            phoenix_portfolio_url = f"https://www.phoenix.trade/portfolio?ghost={wallet_addr}"

            alert_text = (
                f"🦅 <b>تراکنش جدید Phoenix ثبت شد!</b>\n\n"
                f"🏷 <b>نام ولت:</b> {safe_wallet_name}\n"
                f"🏢 <b>بخش:</b> {phoenix_market_type}\n"
                f"👤 <b>آدرس:</b> <code>{wallet_addr[:6]}...{wallet_addr[-4:]}</code>\n"
                f"📌 <b>نوع دستور:</b> {action_type}\n"
                f"📊 <b>وضعیت:</b> {status}\n"
                f"⏰ <b>زمان:</b> {time_str}\n\n"
                f"💡 <i>جهت مشاهده جزئیات پوزیشن و پورتفولیو:</i>\n"
                f"🔗 <a href='https://solscan.io/tx/{sig}'>مشاهده تراکنش در Solscan</a>\n"
                f"🦅 <a href='{phoenix_portfolio_url}'>مشاهده پورتفولیو زنده در Phoenix</a>"
            )

            asyncio.create_task(
                send_telegram_alert(
                    session,
                    alert_text,
                    log_label=f"[{phoenix_market_type}] for {wallet_name}: {sig[:8]}"
                )
            )


async def main():
    print(f"🚀 Phoenix Tracker Active using [{config_name}.py]...")
    print(f"🔌 Loaded {len(helius_urls)} Helius key(s) and {len(backup_rpcs)} backup RPC(s).")
    last_signatures = {}

    async with aiohttp.ClientSession() as session:
        await send_telegram_alert(
            session,
            f"🚀 <b>Phoenix Multi-Wallet Tracker Active ({html.escape(config_name)}.py).</b>",
            log_label="(Startup message)"
        )

        while True:
            start_time = time.time()

            tasks = [
                monitor_wallet(session, addr, name, last_signatures)
                for addr, name in TARGET_WALLETS.items()
            ]
            await asyncio.gather(*tasks)

            elapsed = time.time() - start_time
            sleep_time = max(0.1, POLL_INTERVAL - elapsed)
            await asyncio.sleep(sleep_time)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBot Stopped.")
