import os
import json
import time
from datetime import datetime, timezone
import requests
import yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = str(os.environ["TELEGRAM_CHAT_ID"])
BASE_URL = f"https://api.telegram.org/bot{TOKEN}"
STATE_FILE = "state.json"

DEFAULT_WATCHLIST = {
    "Nasdaq 100": "QQQ",
    "Nvidia": "NVDA",
    "Tesla": "TSLA",
    "Meta": "META",
    "Bitcoin": "BTC-USD",
    "Solana": "SOL-USD",
}

CATALYSEURS = [
    "contract", "deal", "partnership", "approval", "fda",
    "earnings", "beat", "guidance", "upgrade", "acquisition",
    "launch", "breakthrough", "ai", "defense"
]

def charger_etat():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            etat = json.load(f)
    else:
        etat = {"last_update_id": 0, "positions": {}, "alertes_envoyees": {}}

    if "watchlist" not in etat:
        etat["watchlist"] = DEFAULT_WATCHLIST.copy()
    if "positions" not in etat:
        etat["positions"] = {}
    if "alertes_envoyees" not in etat:
        etat["alertes_envoyees"] = {}
    return etat

def sauvegarder_etat(etat):
    with open(STATE_FILE, "w") as f:
        json.dump(etat, f, indent=2)

def envoyer_telegram(message):
    requests.post(
        f"{BASE_URL}/sendMessage",
        data={"chat_id": CHAT_ID, "text": message, "parse_mode": "Markdown"},
        timeout=10,
    )

def calculer_rsi(series, period=14):
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(window=period).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

def verifier_vix():
    try:
        df = yf.Ticker("^VIX").history(period="5d")
        return float(df["Close"].iloc[-1])
    except Exception:
        return 0.0

def verifier_earnings(sym):
    try:
        cal = yf.Ticker(sym).calendar
        if not cal or "Earnings Date" not in cal:
            return None
        dates = cal["Earnings Date"]
        if not isinstance(dates, list):
            dates = [dates]
        maintenant = datetime.now(timezone.utc).date()
        for d in dates:
            if hasattr(d, "date"):
                d = d.date()
            diff = (d - maintenant).days
            if 0 <= diff <= 3:
                return f"Earnings dans {diff}j" if
