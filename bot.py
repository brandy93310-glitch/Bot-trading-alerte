import os
import json
import math
import datetime
import requests
import yfinance as yf
import pandas as pd

# ==========================================
# CONFIGURATION & VARIABLES D'ENVIRONNEMENT
# ==========================================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")  # Optionnel (Google AI Studio)
STATE_FILE = "state.json"

DEFAULT_WATCHLIST = {
    "Nasdaq 100": "QQQ",
    "Apple": "AAPL",
    "Microsoft": "MSFT",
    "Amazon": "AMZN",
    "Alphabet": "GOOGL",
    "Nvidia": "NVDA",
    "Meta": "META",
    "Broadcom": "AVGO",
    "AMD": "AMD",
    "Applied Materials": "AMAT",
    "Eli Lilly": "LLY",
    "Vertex": "VRTX",
    "Biogen": "BIIB",
    "AbbVie": "ABBV",
    "UnitedHealth": "UNH",
    "Zoetis": "ZTS",
    "JPMorgan": "JPM",
    "Bank of America": "BAC",
    "Visa": "V",
    "Costco": "COST",
    "Walmart": "WMT",
    "LVMH": "MC.PA",
    "ExxonMobil": "XOM",
    "TotalEnergies": "TTE.PA",
    "Caterpillar": "CAT",
    "Bitcoin": "BTC-USD",
    "Ethereum": "ETH-USD",
}

# ==========================================
# GESTION DE L'ÉTAT (MÉMOIRE)
# ==========================================
def charger_etat():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                etat = json.load(f)
        except Exception:
            etat = {}
    else:
        etat = {}

    etat.setdefault("watchlist", DEFAULT_WATCHLIST.copy())
    etat.setdefault("positions", {})      # {ticker: {"prix_achat": float, "max_prix": float}}
    etat.setdefault("last_update_id", 0)
    etat.setdefault("last_alerts", {})    # {ticker_type: "YYYY-MM-DD"}
    return etat

def sauvegarder_etat(etat):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(etat, f, indent=2, ensure_ascii=False)

# ==========================================
# COMMUNICATION TELEGRAM
# ==========================================
def envoyer_telegram(message):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("TELEGRAM_TOKEN ou CHAT_ID manquant.")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    blocs = [message[i:i+3900] for i in range(0, len(message), 3900)]
    for bloc in blocs:
        payload = {"chat_id": CHAT_ID, "text": bloc}
        try:
            r = requests.post(url, json=payload, timeout=15)
            if r.status_code != 200:
                print(f"Erreur Telegram: {r.text}")
        except Exception as e:
            print(f"Exception Telegram: {e}")

# ==========================================
# RÉGIME DE MARCHÉ (MACRO : VIX & S&P 500)
# ==========================================
def analyser_macro():
    """Analyse le VIX et la tendance du S&P 500."""
    macro = {"vix": None, "sp500_haussier": True, "stress": False, "resume": "Normal"}
    try:
        vix_df = yf.download("^VIX", period="1mo", progress=False, auto_adjust=True)
        if not vix_df.empty:
            vix = float(vix_df["Close"].squeeze().iloc[-1])
            macro["vix"] = round(vix, 1)
            if vix >= 25:
                macro["stress"] = True
                macro["resume"] = f"Panique (VIX {vix:.1f})"
            elif vix >= 20:
                macro["resume"] = f"Volatil (VIX {vix:.1f})"
            else:
                macro["resume"] = f"Calme (VIX {vix:.1f})"
    except Exception:
        pass

    try:
        sp_df = yf.download("^GSPC", period="1y", progress=False, auto_adjust=True)
        if not sp_df.empty and len(sp_df) >= 200:
            close = sp_df["Close"].squeeze()
            ma200 = float(close.rolling(200).mean().iloc[-1])
            prix = float(close.iloc[-1])
            macro["sp500_haussier"] = prix > ma200
            if not macro["sp500_haussier"]:
                macro["stress"] = True
    except Exception:
        pass

    return macro

# ==========================================
# CERVEAU IA FACTUEL (GEMINI API)
# ==========================================
def analyser_risque_ia(nom, ticker, news_titres):
    """Retourne un dict {'risque': 'FAIBLE'|'MOYEN'|'CRITIQUE', 'contre': str}."""
    if not GEMINI_API_KEY or not news_titres:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
    titres_str = "\n".join([f"- {t}" for t in news_titres[:4]])
    prompt = (
        f"Analyse strictement factuelle (ZERO sentiment) pour {nom} ({ticker}).\n"
        f"Titres récents :\n{titres_str}\n\n"
        "Cherche uniquement un fait grave vérifiable : procès majeur, échec clinique, baisse de prévisions, enquête, faillite.\n"
        "Réponds EXACTEMENT sur ce format en 2 lignes :\n"
        "RISQUE: FAIBLE (ou MOYEN ou CRITIQUE)\n"
        "FAIT: une seule phrase très courte de 15 mots maximum."
    )
    try:
        r = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=12)
        if r.status_code == 200:
            txt = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            risque = "FAIBLE"
            fait = ""
            for ligne in txt.splitlines():
                if ligne.upper().startswith("RISQUE:"):
                    val = ligne.split(":", 1)[1].strip().upper()
                    if "CRITIQUE" in val:
                        risque = "CRITIQUE"
                    elif "MOYEN" in val:
                        risque = "MOYEN"
                elif ligne.upper().startswith("FAIT:"):
                    fait = ligne.split(":", 1)[1].strip()
            return {"risque": risque, "fait": fait}
    except Exception as e:
        print(f"Erreur Gemini: {e}")
    return None

# ==========================================
# INDICATEURS TECHNIQUES & MINI-BACKTEST
# ==========================================
def devise_de(ticker):
    if ticker.endswith((".PA", ".DE", ".AS", ".BR", ".MI", ".MC")):
        return "€"
    return "$"

def calculer_indicateurs(df):
    close = df["Close"].squeeze()
    high = df["High"].squeeze()
    low = df["Low"].squeeze()
    vol = df["Volume"].squeeze()

    # RSI 14 (Wilder)
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(com=13, min_periods=14).mean()
    avg_loss = loss.ewm(com=13, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))

    # Moyennes mobiles
    ma50 = close.rolling(50).mean()
    ma200 = close.rolling(200).mean()

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd_hist = (ema12 - ema26) - (ema12 - ema26).ewm(span=9, adjust=False).mean()

    # Bandes de Bollinger (20, 2)
    bb_mid = close.rolling(20).mean()
    bb_std = close.rolling(20).std()
    bb_low = bb_mid - 2 * bb_std

    # ATR 14
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs()
    ], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()

    # Volume relatif
    vol_moy20 = vol.rolling(20).mean()

    # Mini-Backtest sur l'historique (RSI < 35 -> gain à +20 séances)
    win_rate = None
    gain_moy = None
    nb_signaux = 0
    if len(close) > 100:
        signaux = rsi < 35
        retours = []
        dernier_idx = -25
        for i in range(20, len(close) - 21):
            if bool(signaux.iloc[i]) and (i - dernier_idx >= 15):
                p0 = float(close.iloc[i])
                p1 = float(close.iloc[i + 20])
                if p0 > 0:
                    retours.append(((p1 - p0) / p0) * 100)
                    dernier_idx = i
        if retours:
            nb_signaux = len(retours)
            gagnants = sum(1 for x in retours if x > 0)
            win_rate = round((gagnants / nb_signaux) * 100)
            gain_moy = round(sum(retours) / nb_signaux, 1)

    dernier_prix = float(close.iloc[-1])
    dernier_atr = float(atr.iloc[-1]) if not math.isnan(atr.iloc[-1]) else dernier_prix * 0.03

    return {
        "prix": dernier_prix,
        "rsi": float(rsi.iloc[-1]),
        "ma50": float(ma50.iloc[-1]) if not math.isnan(ma50.iloc[-1]) else None,
        "ma200": float(ma200.iloc[-1]) if not math.isnan(ma200.iloc[-1]) else None,
        "macd_hist": float(macd_hist.iloc[-1]),
        "macd_hist_prev": float(macd_hist.iloc[-2]) if len(macd_hist) > 1 else 0.0,
        "bb_low": float(bb_low.iloc[-1]),
        "atr": dernier_atr,
        "ratio_vol": float(vol.iloc[-1] / vol_moy20.iloc[-1]) if vol_moy20.iloc[-1] > 0 else 1.0,
        "win_rate": win_rate,
        "gain_moy": gain_moy,
        "nb_signaux": nb_signaux,
    }

def infos_fondamentales(t_obj, prix):
    upside = None
    news_titres = []
    jours_earnings = None
    earnings_str = None
    try:
        info = t_obj.info or {}
        target = info.get("targetMeanPrice")
        if target and prix > 0:
            upside = ((target - prix) / prix) * 100
    except Exception:
        pass

    try:
        news = t_obj.news or []
        for item in news[:4]:
            titre = item.get("title") or item.get("content", {}).get("title")
            if titre:
                news_titres.append(titre)
    except Exception:
        pass

    try:
        cal = t_obj.calendar
        if isinstance(cal, dict) and "Earnings Date" in cal and cal["Earnings Date"]:
            ed = cal["Earnings Date"][0]
            if isinstance(ed, datetime.datetime):
                ed = ed.date()
            if isinstance(ed, datetime.date):
                delta_j = (ed - datetime.date.today()).days
                if delta_j >= 0:
                    jours_earnings = delta_j
                    earnings_str = ed.strftime("%d/%m/%Y")
    except Exception:
        pass

    return upside, news_titres, jours_earnings, earnings_str

# ==========================================
# LECTURE DES COMMANDES TELEGRAM (MULTI-LIGNES)
# ==========================================
def lire_commandes(etat):
    if not TELEGRAM_TOKEN:
        return
    offset = etat.get("last_update_id", 0) + 1
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates?offset={offset}&timeout=5"
    try:
        r = requests.get(url, timeout=15).json()
    except Exception as e:
        print(f"Erreur getUpdates: {e}")
        return

    reponses = []
    for upd in r.get("result", []):
        etat["last_update_id"] = upd["update_id"]
        msg = upd.get("message", {})
        if str(msg.get("chat", {}).get("id", "")) != str(CHAT_ID):
            continue

        texte = msg.get("text", "").strip()
        for ligne in texte.splitlines():
            parts = ligne.strip().split()
            if not parts:
                continue
            cmd = parts[0].lower()

            if cmd == "watch" and len(parts) >= 2:
                ticker = parts[1].upper()
                nom = " ".join(parts[2:]) if len(parts) >= 3 else ticker
                etat["watchlist"][nom] = ticker
                reponses.append(f"👀 {nom} ({ticker}) ajouté.")

            elif cmd == "unwatch" and len(parts) >= 2:
                cible = parts[1].upper()
                supprimes = [k for k, v in etat["watchlist"].items() if v.upper() == cible or k.upper() == cible]
                for k in supprimes:
                    del etat["watchlist"][k]
                reponses.append(f"🗑 {cible} retiré." if supprimes else f"❓ {cible} introuvable.")

            elif cmd == "achat" and len(parts) >= 3:
                ticker = parts[1].upper()
                try:
                    prix = float(parts[2].replace(",", "."))
                    etat["positions"][ticker] = {"prix_achat": prix, "max_prix": prix}
                    reponses.append(f"✅ Position enregistrée : {ticker} à {prix:.2f}{devise_de(ticker)}")
                except ValueError:
                    reponses.append("⚠️ Format : achat TICKER PRIX")

            elif cmd == "vente" and len(parts) >= 2:
                ticker = parts[1].upper()
                if ticker in etat["positions"]:
                    del etat["positions"][ticker]
                    reponses.append(f"💰 Position {ticker} clôturée.")
                else:
                    reponses.append(f"❓ Aucune position ouverte sur {ticker}.")

            elif cmd == "watchlist":
                lignes = [f"• {k} ({v})" for k, v in etat["watchlist"].items()]
                reponses.append("📋 Ta Watchlist :\n" + "\n".join(lignes))

            elif cmd == "positions":
                if not etat["positions"]:
                    reponses.append("📭 Aucune position enregistrée.")
                else:
                    lignes = [f"• {t} : acheté à {d['prix_achat']:.2f}{devise_de(t)}" for t, d in etat["positions"].items()]
                    reponses.append("💼 Tes positions :\n" + "\n".join(lignes))

            elif cmd == "status":
                envoyer_telegram(generer_status(etat))

            elif cmd == "help":
                reponses.append(
                    "🤖 Commandes Bot Niveau 100 (Quant) :\n"
                    "• status — Tableau de bord + Macro\n"
                    "• watchlist — Voir tous tes actifs\n"
                    "• watch TICKER NOM — Ajouter (multi-lignes OK)\n"
                    "• unwatch TICKER — Retirer\n"
                    "• achat TICKER PRIX — Suivre une position\n"
                    "• vente TICKER — Clôturer une position\n"
                    "• positions — Voir tes positions"
                )

    if reponses:
        envoyer_telegram("\n".join(reponses))

# ==========================================
# TABLEAU DE BORD & SCAN PRINCIPAL QUANT
# ==========================================
def generer_status(etat):
    macro = analyser_macro()
    sp_txt = "Haussier ↗" if macro["sp500_haussier"] else "Baissier ↘"
    lignes = [f"📊 TABLEAU DE BORD | {macro['resume']} | S&P500 {sp_txt}"]
    for nom, ticker in etat["watchlist"].items():
        try:
            df = yf.download(ticker, period="1y", progress=False, auto_adjust=True)
            if df.empty or len(df) < 30:
                continue
            ind = calculer_indicateurs(df)
            dev = devise_de(ticker)
            if ind["rsi"] < 35:
                icone = "🟢"
            elif ind["rsi"] > 72:
                icone = "🔴"
            else:
                icone = "⚪"
            tendance = "↗" if (ind["ma200"] and ind["prix"] > ind["ma200"]) else "↘"
            lignes.append(f"{icone} {nom} ({ticker}) : {ind['prix']:.2f}{dev} | RSI {ind['rsi']:.1f} {tendance}")
        except Exception:
            continue
    return "\n".join(lignes)

def analyser_marches(etat):
    aujourdhui = datetime.date.today().isoformat()
    macro = analyser_macro()
    alertes = []

    for nom, ticker in etat["watchlist"].items():
        try:
            # 2 ans d'historique pour le mini-backtest Quant
            df = yf.download(ticker, period="2y", progress=False, auto_adjust=True)
            if df.empty or len(df) < 60:
                continue
            ind = calculer_indicateurs(df)
            dev = devise_de(ticker)
            prix = ind["prix"]
            rsi = ind["rsi"]

            # --- 1. GESTION DES POSITIONS OUVERTES (STOP-LOSS / TRAILING) ---
            if ticker in etat["positions"]:
                pos = etat["positions"][ticker]
                pa = pos["prix_achat"]
                pos["max_prix"] = max(pos.get("max_prix", pa), prix)
                perf = ((prix - pa) / pa) * 100
                recul_max = ((prix - pos["max_prix"]) / pos["max_prix"]) * 100

                cle_sl = f"{ticker}_SL"
                if (perf <= -15 or recul_max <= -12) and etat["last_alerts"].get(cle_sl) != aujourdhui:
                    etat["last_alerts"][cle_sl] = aujourdhui
                    alertes.append(
                        f"🛑 **ALERTE RISQUE : {nom} ({ticker})** — {prix:.2f}{dev}\n"
                        f"CONTRE : Position à {perf:+.1f}% vs achat ({recul_max:.1f}% depuis le plus haut).\n"
                        f"VERDICT : Stop-Loss ou Trailing Stop touché — réévalue ta sortie."
                    )

            # --- 2. SIGNAL D'ACHAT QUANT (SCORE /10 + BACKTEST + R/R + IA) ---
            cle_buy = f"{ticker}_BUY"
            if rsi < 35 and etat["last_alerts"].get(cle_buy) != aujourdhui:
                t_obj = yf.Ticker(ticker)
                upside, news_titres, jours_earnings, earnings_str = infos_fondamentales(t_obj, prix)

                sl_suggere = max(0, prix - 2 * ind["atr"])
                tp_suggere = prix + 3.5 * ind["atr"]
                risque = max(0.01, prix - sl_suggere)
                rr_ratio = round((tp_suggere - prix) / risque, 1)

                # Calcul du Score Quant /10
                score = 0.0
                pours = []
                contres = []

                if rsi < 30:
                    score += 2.5
                    pours.append(f"RSI très bas ({rsi:.1f})")
                else:
                    score += 1.5
                    pours.append(f"RSI survendu ({rsi:.1f})")

                if ind["ma200"] and prix > ind["ma200"]:
                    score += 2.0
                    pours.append("tendance MA200 intacte")
                else:
                    contres.append("sous la MA200 (tendance fragile)")

                if ind["win_rate"] is not None and ind["nb_signaux"] >= 2:
                    if ind["win_rate"] >= 65:
                        score += 2.0
                        pours.append(f"{ind['win_rate']}% de rebonds hist. à 20j ({ind['gain_moy']:+.1f}%)")
                    elif ind["win_rate"] < 50:
                        score -= 1.0
                        contres.append(f"backtest faible ({ind['win_rate']}% à 20j)")

                if ind["macd_hist"] > ind["macd_hist_prev"]:
                    score += 1.0
                    pours.append("MACD en reprise")

                if ind["prix"] <= ind["bb_low"] * 1.02:
                    score += 1.0
                    pours.append("bas de Bollinger")

                if upside is not None and upside >= 10:
                    score += 1.0
                    pours.append(f"potentiel analystes +{upside:.0f}%")

                if rr_ratio >= 1.5:
                    score += 0.5

                # Malus Macro
                if macro["stress"]:
                    score -= 1.0
                    contres.append(f"marché tendu ({macro['resume']})")

                # Malus / Veto Earnings
                if jours_earnings is not None and jours_earnings <= 5:
                    score -= 2.0
                    contres.append(f"earnings très proches (J-{jours_earnings}, {earnings_str})")

                # Analyse factuelle IA (Gemini)
                ia = analyser_risque_ia(nom, ticker, news_titres)
                veto_ia = False
                if ia:
                    if ia["risque"] == "CRITIQUE":
                        score -= 3.0
                        veto_ia = True
                        contres.insert(0, f"alerte news critique : {ia['fait']}")
                    elif ia["risque"] == "MOYEN" and ia["fait"]:
                        contres.append(f"news : {ia['fait']}")

                score = max(0.0, min(10.0, round(score, 1)))

                # Filtre final : on envoie seulement si score >= 4 (ou si veto IA pour prévenir)
                if score >= 4.0 or veto_ia:
                    etat["last_alerts"][cle_buy] = aujourdhui

                    ligne_pour = ", ".join(pours[:3]) if pours else "signal technique seul"
                    ligne_contre = ", ".join(contres[:2]) if contres else "aucun risque majeur détecté"

                    if veto_ia or score < 4.5:
                        verdict = f"À éviter — risque trop élevé (SL {sl_suggere:.2f}{dev})."
                    elif score >= 7.5:
                        verdict = f"Favorable — R/R {rr_ratio}x (SL {sl_suggere:.2f}{dev} | TP {tp_suggere:.2f}{dev})."
                    else:
                        verdict = f"Prudent — attends confirmation volume (SL {sl_suggere:.2f}{dev} | TP {tp_suggere:.2f}{dev})."

                    alertes.append(
                        f"🟢 {nom} ({ticker}) — {prix:.2f}{dev} | Score : {score}/10\n"
                        f"POUR : {ligne_pour}.\n"
                        f"CONTRE : {ligne_contre}.\n"
                        f"VERDICT : {verdict}"
                    )

            # --- 3. SIGNAL DE VENTE / PRISE DE BÉNÉFICES ---
            cle_sell = f"{ticker}_SELL"
            if rsi > 72 and etat["last_alerts"].get(cle_sell) != aujourdhui:
                etat["last_alerts"][cle_sell] = aujourdhui
                alertes.append(
                    f"🔴 {nom} ({ticker}) — {prix:.2f}{dev} | SURACHAT (RSI {rsi:.1f})\n"
                    f"CONTRE : Hausse trop rapide, risque de repli technique.\n"
                    f"VERDICT : Prise de bénéfices partielle envisageable."
                )

        except Exception as e:
            print(f"Erreur sur {ticker}: {e}")

    if alertes:
        envoyer_telegram("🚨 ALERTES QUANT NIVEAU 100\n\n" + "\n\n".join(alertes))

# ==========================================
# LANCEMENT
# ==========================================
if __name__ == "__main__":
    etat = charger_etat()
    lire_commandes(etat)
    analyser_marches(etat)
    sauvegarder_etat(etat)
