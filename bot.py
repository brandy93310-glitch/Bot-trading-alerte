import os
import json
import time
import requests
import yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = str(os.environ["TELEGRAM_CHAT_ID"])
BASE_URL = f"https://api.telegram.org/bot{TOKEN}"
STATE_FILE = "state.json"

WATCHLIST = {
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
            return json.load(f)
    return {"last_update_id": 0, "positions": {}, "alertes_envoyees": {}}

def sauvegarder_etat(etat):
    with open(STATE_FILE, "w") as f:
        json.dump(etat, f, indent=2)

def envoyer_telegram(message):
    requests.post(
        f"{BASE_URL}/sendMessage",
        data={"chat_id": CHAT_ID, "text": message, "parse_mode": "Markdown"},
        timeout=10,
    )

def lire_commandes(etat):
    offset = etat.get("last_update_id", 0) + 1
        try:
        resp = requests.get(f"{BASE_URL}/getUpdates?offset={offset}", timeout=10)
        print("STATUS TELEGRAM:", resp.status_code, resp.text)
        r = resp.json()
    except Exception as e:
        print("ERREUR TELEGRAM:", e)
        return

    for upd in r.get("result", []):
        etat["last_update_id"] = upd["update_id"]
        msg = upd.get("message", {})
        if str(msg.get("chat", {}).get("id")) != CHAT_ID:
            continue
        texte = msg.get("text", "").strip()
        parts = texte.split()
        if not parts:
            continue
        cmd = parts[0].lower()

        if cmd == "achat" and len(parts) >= 3:
            symbol = parts[1].upper()
            try:
                prix = float(parts[2].replace(",", "."))
                etat["positions"][symbol] = {"prix_achat": prix, "plus_haut": prix}
                envoyer_telegram(f"✅ Position enregistrée : *{symbol}* acheté à *{prix:.2f}*.")
            except ValueError:
                envoyer_telegram("⚠️ Format invalide. Exemple : `achat NVDA 135.5`")

        elif cmd == "vente" and len(parts) >= 2:
            symbol = parts[1].upper()
            if symbol in etat["positions"]:
                del etat["positions"][symbol]
                envoyer_telegram(f"🗑️ Position retirée : *{symbol}*.")
            else:
                envoyer_telegram(f"ℹ️ *{symbol}* n'était pas dans tes positions.")

        elif cmd == "positions":
            if not etat["positions"]:
                envoyer_telegram("Aucune position enregistrée. Envoie `achat TICKER PRIX` pour en ajouter.")
            else:
                lignes = ["💼 *Tes positions suivies :*"]
                for sym, info in etat["positions"].items():
                    lignes.append(f"- *{sym}* : achat {info['prix_achat']:.2f} | sommet {info['plus_haut']:.2f}")
                envoyer_telegram("\n".join(lignes))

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

def peut_alerter(etat, cle, cooldown_heures=24):
    maintenant = time.time()
    dernier = etat["alertes_envoyees"].get(cle, 0)
    if maintenant - dernier >= cooldown_heures * 3600:
        etat["alertes_envoyees"][cle] = maintenant
        return True
    return False

def chasser_emergentes(etat):
    url = "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?formatted=false&scrIds=day_gainers&count=15"
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        quotes = r.json()["finance"]["result"][0]["quotes"]
    except Exception:
        return []

    alertes = []
    for q in quotes:
        sym = q.get("symbol", "")
        var_pct = q.get("regularMarketChangePercent", 0)
        prix = q.get("regularMarketPrice", 0)
        vol = q.get("regularMarketVolume", 0)
        vol_moy = q.get("averageDailyVolume3Month", 1) or 1
        rvol = vol / vol_moy

        if var_pct >= 5 and rvol >= 2.0 and prix >= 5:
            if not peut_alerter(etat, f"EMERG_{sym}", 24):
                continue
            news = yf.Ticker(sym).news[:3]
            actu = next((n.get("title", "") for n in news if any(m in n.get("title", "").lower() for m in CATALYSEURS)), "")
            if actu:
                alertes.append(f"🚀 *ÉMERGENTE* : *{sym}*\nPrix : {prix:.2f} (+{var_pct:.1f}%) | Volume : x{rvol:.1f}\nActu : {actu}")
    return alertes

def analyser_marches(etat):
    alertes = []
    vix = verifier_vix()
    note_vix = f"\n⚠️ _Marché tendu (VIX {vix:.1f})_" if vix >= 25 else ""

    for nom, sym in WATCHLIST.items():
        if sym in etat["positions"]:
            continue
        df = yf.Ticker(sym).history(period="1y")
        if len(df) < 200:
            continue
        prix = float(df["Close"].iloc[-1])
        ma200 = float(df["Close"].rolling(200).mean().iloc[-1])
        rsi = float(calculer_rsi(df["Close"]).iloc[-1])

        if rsi < 35 and prix > ma200 * 0.85:
            if peut_alerter(etat, f"BUY_{sym}", 24):
                alertes.append(f"🟢 *ACHAT* : {nom} (`{sym}`)\nPrix : {prix:.2f} | RSI : {rsi:.1f}{note_vix}")

    for sym, info in list(etat["positions"].items()):
        df = yf.Ticker(sym).history(period="1y")
        if len(df) < 50:
            continue
        prix = float(df["Close"].iloc[-1])
        rsi = float(calculer_rsi(df["Close"]).iloc[-1])
        if prix > info["plus_haut"]:
            info["plus_haut"] = prix

        perf = ((prix - info["prix_achat"]) / info["prix_achat"]) * 100
        baisse_sommet = ((prix - info["plus_haut"]) / info["plus_haut"]) * 100

        raison = None
        if rsi > 72:
            raison = "RSI en surchauffe"
        elif perf <= -15:
            raison = "Stop-loss (-15%)"
        elif info["plus_haut"] > info["prix_achat"] * 1.10 and baisse_sommet <= -12:
            raison = "Trailing Stop (-12% du sommet)"

        if raison and peut_alerter(etat, f"SELL_{sym}", 24):
            alertes.append(f"🔴 *VENTE* ({raison}) : `{sym}`\nPrix : {prix:.2f} ({perf:+.1f}%) | RSI : {rsi:.1f}")

    alertes.extend(chasser_emergentes(etat))

    if alertes:
        envoyer_telegram("🚨 *Alertes Trading*\n\n" + "\n\n".join(alertes))

if __name__ == "__main__":
    etat = charger_etat()
    lire_commandes(etat)
    analyser_marches(etat)
    sauvegarder_etat(etat)