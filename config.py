import os

# --- SECRETS ---
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# --- SETTINGS ---
BOT_CONFIG = {
    "ticker": "PAXG/USD",       
    "timeframe": "5m",          
    "loop_enabled": True,
    "loop_interval": 300,       
    "risk_reward": 2.0,
    "strategy_time": "09:30"  # New Configurable Strategy Time (EST)
}
