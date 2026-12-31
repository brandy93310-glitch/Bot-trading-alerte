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
                return f"Earnings dans {diff}j" if diff > 0 else "Earnings AUJOURD'HUI"
    except Exception:
        pass
    return None

def generer_status(etat):
    vix = verifier_vix()
    etat_vix = "Tendu ⚠️" if vix >= 25 else "Calme 🟢"
    lignes = [f"📊 *TABLEAU DE BORD*", f"VIX : *{vix:.1f}* ({etat_vix})\n"]

    lignes.append("💼 *Positions ouvertes :*")
    if not etat["positions"]:
        lignes.append("_Aucune position._")
    else:
        for sym, info in etat["positions"].items():
            try:
                df = yf.Ticker(sym).history(period="1mo")
                prix = float(df["Close"].iloc[-1])
                pa = info["prix_achat"]
                qte = info.get("quantite", 1.0)
                perf_pct = ((prix - pa) / pa) * 100
                pnl_val = (prix - pa) * qte
                sl_prix = pa * 0.85
                dist_sl = ((prix - sl_prix) / prix) * 100
                lignes.append(
                    f"- *{sym}* ({qte:g}) : {prix:.2f} | *{perf_pct:+.1f}%* ({pnl_val:+.2f}) | SL dans -{dist_sl:.1f}%"
                )
            except Exception:
                lignes.append(f"- *{sym}* : erreur récupération prix")

    lignes.append("\n👀 *Watchlist (RSI 14) :*")
    if not etat["watchlist"]:
        lignes.append("_Watchlist vide._")
    else:
        for nom, sym in etat["watchlist"].items():
            try:
                df = yf.Ticker(sym).history(period="3mo")
                if len(df) >= 15:
                    prix = float(df["Close"].iloc[-1])
                    rsi = float(calculer_rsi(df["Close"]).iloc[-1])
                    icone = "🟢" if rsi < 35 else ("🔴" if rsi > 72 else "⚪")
                    earn = verifier_earnings(sym)
                    tag_earn = f" ⚠️ {earn}" if earn else ""
                    lignes.append(f"{icone} *{sym}* : {prix:.2f} | RSI *{rsi:.1f}*{tag_earn}")
            except Exception:
                lignes.append(f"⚪ *{sym}* : erreur données")

    return "\n".join(lignes)

def lire_commandes(etat):
    offset = etat.get("last_update_id", 0) + 1
    try:
        r = requests.get(f"{BASE_URL}/getUpdates?offset={offset}", timeout=10).json()
    except Exception:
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
                qte = float(parts[3].replace(",", ".")) if len(parts) >= 4 else 1.0
                etat["positions"][symbol] = {
                    "prix_achat": prix,
                    "quantite": qte,
                    "plus_haut": prix,
                }
                envoyer_telegram(f"✅ Position enregistrée : *{qte:g} {symbol}* à *{prix:.2f}*.")
            except ValueError:
                envoyer_telegram("⚠️ Format invalide. Exemple : `achat NVDA 135.5 2`")

        elif cmd == "vente" and len(parts) >= 2:
            symbol = parts[1].upper()
            if symbol in etat["positions"]:
                del etat["positions"][symbol]
                envoyer_telegram(f"🗑️ Position retirée : *{symbol}*.")
            else:
                envoyer_telegram(f"ℹ️ *{symbol}* n'était pas dans tes positions.")

        elif cmd == "positions":
            if not etat["positions"]:
                envoyer_telegram("Aucune position enregistrée. Envoie `achat TICKER PRIX [QTE]` pour en ajouter.")
            else:
                lignes = ["💼 *Tes positions suivies :*"]
                for sym, info in etat["positions"].items():
                    qte = info.get("quantite", 1.0)
                    lignes.append(
                        f"- *{sym}* ({qte:g}) : achat {info['prix_achat']:.2f} | sommet {info['plus_haut']:.2f}"
                    )
                envoyer_telegram("\n".join(lignes))

        elif cmd == "watch" and len(parts) >= 2:
            symbol = parts[1].upper()
            nom = " ".join(parts[2:]) if len(parts) >= 3 else symbol
            etat["watchlist"][nom] = symbol
            envoyer_telegram(f"👀 *{symbol}* ajouté à ta watchlist.")

        elif cmd == "unwatch" and len(parts) >= 2:
            cible = parts[1].upper()
            retire = False
            for k, v in list(etat["watchlist"].items()):
                if v.upper() == cible or k.upper() == cible:
                    del etat["watchlist"][k]
                    retire = True
            if retire:
                envoyer_telegram(f"🗑️ *{cible}* retiré de ta watchlist.")
            else:
                envoyer_telegram(f"ℹ️ *{cible}* introuvable dans ta watchlist.")

        elif cmd == "watchlist":
            if not etat["watchlist"]:
                envoyer_telegram("Ta watchlist est vide. Utilise `watch TICKER`.")
            else:
                lignes = ["👀 *Ta watchlist actuelle :*"]
                for nom, sym in etat["watchlist"].items():
                    lignes.append(f"- {nom} (`{sym}`)")
                envoyer_telegram("\n".join(lignes))

        elif cmd == "status":
            envoyer_telegram(generer_status(etat))
