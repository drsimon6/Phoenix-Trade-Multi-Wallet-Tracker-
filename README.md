# Phoenix Trade Multi-Wallet Tracker 🦅

A lightweight, ultra-fast asynchronous Python monitoring bot designed to track target wallets on Phoenix Trade (Solana DEX) and send instant alert notifications directly to Telegram.

Built using pure Solana JSON-RPC API calls and `aiohttp` with zero heavy Web3 dependencies.

---

## 📌 Project Structure

```text
Phoenix-Trade-Multi-Wallet-Tracker/
├── main.py
├── config.py                  # Primary instance configuration (keep private)
├── config_high_volume.py      # (Optional) Secondary instance configuration
├── requirements.txt
├── README.md
└── .gitignore
```

## ✨ Features

- ⚡ **Ultra-Fast Asynchronous Architecture:** Powered by `asyncio` and `aiohttp` with `confirmed` commitment for low-latency alerts.
- 🆕 **Solana Transaction v0 & v1 Support:** Uses `maxSupportedTransactionVersion: 1` and inspects `accountKeys`, Address Lookup Tables (`loadedAddresses`), and CPI logs (`logMessages`).
- 🔄 **Dynamic Configuration Loader:** Run multiple independent instances using separate config files (e.g., `python3 main.py config_high_volume.py`).
- 🛡️ **Priority Helius Failover & Rate-Limit Control:** Tries Helius keys before public backup RPCs, caps concurrency (`Semaphore`) to reduce `429` bursts, and retries failed transaction fetches up to 5 times before skipping.
- 💓 **Heartbeat & Anti-Spam Logging:** Prints a concise `Alive` status summary every 30 seconds and throttles repeated RPC warnings to at most once every 15 seconds.
- 🔍 **Spot & Perps Support:** Detects both Phoenix Spot (`PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY`) and Phoenix Eternal (`EtrnLzgbS7nMMy5fbD42kXiUzGg8XQzJ972Xtk1cjWih`).
- 📊 **Order Type Detection:** Parses transaction logs to classify Limit Orders, Market Orders, and Cancel Orders.
- 📲 **Safe Rich Telegram Alerts:** Escapes HTML characters in wallet names, logs Telegram API errors instead of failing silently, and includes Solscan & Phoenix portfolio links.

## 🛠️ Prerequisites

- Python 3.10 or higher
- Git installed on your system
- A Telegram Bot (created via `@BotFather`)
- Your Telegram Chat ID (obtained via `@userinfobot`)
- One or more Helius API Keys (recommended for low latency)

## 🚀 Quick Start (Local Setup)

### 1. Clone the Repository

```bash
git clone [https://github.com/drsimon6/Phoenix-Trade-Multi-Wallet-Tracker-.git](https://github.com/drsimon6/Phoenix-Trade-Multi-Wallet-Tracker-.git)
cd Phoenix-Trade-Multi-Wallet-Tracker-
```

### 2. Set Up Virtual Environment & Dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Create Configuration File

Create a `config.py` file in the project root:

```python
# === Bot Configuration ===

# Helius API Keys (Primary RPC)
HELIUS_API_KEYS = [
    "YOUR_HELIUS_API_KEY_1",
    # "YOUR_HELIUS_API_KEY_2",
]

# Backup Public RPCs (Auto-failover target if Helius hits 429 or errors)
RPC_URLS = [
    "[https://api.mainnet-beta.solana.com](https://api.mainnet-beta.solana.com)",
    "[https://solana-rpc.publicnode.com](https://solana-rpc.publicnode.com)",
    "[https://rpc.ankr.com/solana](https://rpc.ankr.com/solana)",
]

# Telegram Credentials
TELEGRAM_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"
TELEGRAM_CHAT_ID = "YOUR_TELEGRAM_CHAT_ID"

# Polling Interval in seconds
# Recommended: 5 to 8 seconds for 10-15 wallets (2-3s for fewer wallets)
POLL_INTERVAL = 5

# Optional: Set True to log skipped non-Phoenix transactions and program IDs
DEBUG = False

# === Target Wallets ===
# Format: "WALLET_ADDRESS": "ALIAS_NAME"
TARGET_WALLETS = {
    "WALLET_ADDRESS_1": "Whale 1",
    "WALLET_ADDRESS_2": "Whale 2",
}
```

### 4. Run the Bot

```bash
# Default config (loads config.py)
python3 main.py

# Or specify a custom config file
python3 main.py config_high_volume.py
```

## 🌐 24/7 VPS Deployment (Ubuntu / Debian)

### Step 1: Update System & Install Packages

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install git python3 python3-pip python3-venv screen -y
```

### Step 2: Clone Repository & Navigate to Directory

```bash
git clone [https://github.com/drsimon6/Phoenix-Trade-Multi-Wallet-Tracker-.git](https://github.com/drsimon6/Phoenix-Trade-Multi-Wallet-Tracker-.git)
cd Phoenix-Trade-Multi-Wallet-Tracker-
```

### Step 3: Create & Activate Virtual Environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Step 4: Create Configuration Files

```bash
nano config.py
```

Paste your settings, then save with `Ctrl + O` -> `Enter` -> `Ctrl + X`.  
*(Optionally create `config_high_volume.py` the same way for a second instance.)*

### Step 5: Launch in Background Screen Sessions

**Primary instance (`phoenix-normal`):**

```bash
screen -S phoenix-normal
source .venv/bin/activate
python3 main.py config.py
```

Detach safely with `Ctrl + A`, then `D`.

**Secondary instance (`phoenix-highvol`):**

```bash
screen -S phoenix-highvol
source .venv/bin/activate
python3 main.py config_high_volume.py
```

Detach safely with `Ctrl + A`, then `D`.

### Step 6: Screen Management Commands

| Action | Command |
| :--- | :--- |
| List active screens | `screen -ls` |
| Re-attach normal instance | `screen -r phoenix-normal` |
| Re-attach high-volume instance | `screen -r phoenix-highvol` |
| Detach from a screen | `Ctrl + A`, then `D` |
| Stop all bot processes | `pkill -f main.py` |
| Kill a specific screen | `screen -XS phoenix-normal quit` |
