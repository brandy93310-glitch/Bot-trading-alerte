import os
import json
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
import requests
import yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = str(os.environ["TELEGRAM_CHAT_ID"])
BASE_URL = f"https://api.telegram.org/bot{TOKEN}"
STATE_FILE = "state.json"

# Watchlist de départ (modifiable ensuite directement via Telegram avec watch / unwatch)
DEFAULT_WATCHLIST = ["QQQ", "NVDA", "TSLA", "META", "BTC-USD", "SOL-USD"]

# Frais estimés par ordre sur Trade Republic (€)
FRAIS_PAR_ORDRE = 1.0

CATALYSEURS = [
    "contract", "deal", "partnership", "approval", "fda",
    "earnings", "beat", "guidance", "upgrade", "acquisition",
    "launch", "breakthrough", "ai", "defense", "contrat", "partenariat"
]

def charger_etat():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            etat = json.load(f)
            etat.setdefault("watchlist", DEFAULT_WATCHLIST)
            etat.setdefault("positions", {})
            etat.setdefault("alertes_envoyees", {})
            etat.setdefault("last_update_id", 0)
            etat.setdefault("last_weekly_recap", "")
            return etat
    return {
        "last_update_id": 0,
        "watchlist": DEFAULT_WATCHLIST,
        "positions": {},
        "alertes_envoyees": {},
        "last_weekly_recap": ""
    }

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

def verifier_earnings_proches(ticker_obj):
    try:
        cal = ticker_obj.calendar
        if not cal:
            return False
        dates = cal.get("Earnings Date", []) if isinstance(cal, dict) else []
        if not dates:
            return False
        prochaine = dates[0]
        if hasattr(prochaine, "date"):
            prochaine = prochaine.date()
        delta = (prochaine - datetime.now(timezone.utc).date()).days
        return 0 <= delta <= 3
    except Exception:
        return False

def chercher_news_google_rss(symbol):
    try:
        query = urllib.parse.quote(f"{symbol} stock OR action")
        url = f"https://news.google.com/rss/search?q={query}&hl=fr&gl=FR&ceid=FR:fr"
        r = requests.get(url, timeout=8)
        root = ET.fromstring(r.content)
        titres = [item.find("title").text for item in root.findall("./channel/item")[:3]]
        return [t for t in titres if t]
    except Exception:
        return []

def peut_alerter(etat, cle, cooldown_heures=24):
    maintenant = time.time()
    dernier = etat["alertes_envoyees"].get(cle, 0)
    if maintenant - dernier >= cooldown_heures * 3600:
        etat["alertes_envoyees"][cle] = maintenant
        return True
    return False

def formater_bilan_positions(etat):
    if not etat["positions"]:
        return "Aucune position ouverte. Envoie `achat TICKER PRIX [QTE]`."
    lignes = []
    for sym, info in etat["positions"].items():
        try:
            df = yf.Ticker(sym).history(period="5d")
            prix = float(df["Close"].iloc[-1])
            qte = info.get("quantite", 1.0)
            pa = info["prix_achat"]
            ph = max(info.get("plus_haut", pa), prix)
            perf_pct = ((prix - pa) / pa) * 100
            gain_net = (prix - pa) * qte - (2 * FRAIS_PAR_ORDRE)
            lignes.append(
                f"- *{sym}* (x{qte:g}) : {prix:.2f} ({perf_pct:+.1f}% | net ~{gain_net:+.1f}€) | sommet {ph:.2f}"
            )
        except Exception:
            lignes.append(f"- *{sym}* : erreur de récupération du prix")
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
            sym = parts[1].upper()
            try:
                prix = float(parts[2].replace(",", "."))
                qte = float(parts[3].replace(",", ".")) if len(parts) >= 4 else 1.0
                etat["positions"][sym] = {"prix_achat": prix, "quantite": qte, "plus_haut": prix}
                envoyer_telegram(f"✅ Enregistré : *{qte:g}x {sym}* à *{prix:.2f}*.")
            except ValueError:
                envoyer_telegram("⚠️ Exemple : `achat NVDA 135.5 2`")

        elif cmd == "vente" and len(parts) >= 2:
            sym = parts[1].upper()
            if sym in etat["positions"]:
                del etat["positions"][sym]
                envoyer_telegram(f"🗑️ Position retirée : *{sym}*.")
            else:
                envoyer_telegram(f"ℹ️ *{sym}* n'était pas dans tes positions.")

        elif cmd == "watch" and len(parts) >= 2:
            sym = parts[1].upper()
            if sym not in etat["watchlist"]:
                etat["watchlist"].append(sym)
                envoyer_telegram(f"👀 *{sym}* ajouté à ta watchlist.")
            else:
                envoyer_telegram(f"ℹ️ *{sym}* est déjà dans ta watchlist.")

        elif cmd == "unwatch" and len(parts) >= 2:
            sym = parts[1].upper()
            if sym in etat["watchlist"]:
                etat["watchlist"].remove(sym)
                envoyer_telegram(f"➖ *{sym}* retiré de ta watchlist.")

        elif cmd == "positions":
            envoyer_telegram("💼 *Tes positions :*\n" + formater_bilan_positions(etat))

        elif cmd in ("status", "check"):
            vix = verifier_vix()
            wl = ", ".join(etat["watchlist"])
            envoyer_telegram(
                f"📡 *Status du Bot*\n"
                f"VIX (peur marché) : *{vix:.1f}*\n"
                f"Watchlist : `{wl}`\n\n"
                f"💼 *Positions :*\n{formater_bilan_positions(etat)}"
            )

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
            titres = [n.get("title", "") for n in yf.Ticker(sym).news[:3]]
            titres.extend(chercher_news_google_rss(sym))
            actu = next((t for t in titres if any(m in t.lower() for m in CATALYSEURS)), "")
            if actu:
                alertes.append(
                    f"🚀 *ÉMERGENTE* : *{sym}*\n"
                    f"Prix : {prix:.2f} (+{var_pct:.1f}%) | Volume : x{rvol:.1f}\n"
                    f"Actu : {actu}"
                )
    return alertes

def analyser_marches(etat):
    alertes = []
    vix = verifier_vix()
    note_vix = f"\n⚠️ _Marché tendu (VIX {vix:.1f})_" if vix >= 25 else ""

    # 1. Watchlist : Score sur 3 critères pour ACHETER
    for sym in etat["watchlist"]:
        if sym in etat["positions"]:
            continue
        t = yf.Ticker(sym)
        df = t.history(period="1y")
        if len(df) < 200:
            continue
        prix = float(df["Close"].iloc[-1])
        ma200 = float(df["Close"].rolling(200).mean().iloc[-1])
        rsi = float(calculer_rsi(df["Close"]).iloc[-1])
        vol_jour = float(df["Volume"].iloc[-1])
        vol_moy = float(df["Volume"].rolling(20).mean().iloc[-1]) or 1

        score = 0
        if rsi < 35:
