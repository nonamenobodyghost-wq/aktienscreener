#!/usr/bin/env python3
"""Aktienscreener: 200-Wochen-Linie, Abstand zum Allzeithoch, Kursrendite p.a.
Quelle der Kurse: Stooq (Wochenkurse, kostenlos, ohne Login).
Aufruf: python screener.py          (echter Lauf)
        python screener.py --demo   (Testdaten, kein Internet)
"""
import csv, io, json, os, sys, random, datetime as dt
import urllib.request

ZONE = 5.0  # +/- Prozent um die 200-Wochen-Linie
URL = "https://stooq.com/q/d/l/?s={sym}&i={i}"
DEMO = "--demo" in sys.argv
OUT = "demo_out" if DEMO else "docs"


def fetch(sym, interval):
    if DEMO:
        return demo_series(sym, interval)
    req = urllib.request.Request(URL.format(sym=sym, i=interval),
                                 headers={"User-Agent": "Mozilla/5.0 (aktienscreener)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read().decode("utf-8", "replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or "Close" not in rows[0]:
        raise ValueError("Keine Kursdaten: " + text[:60].replace("\n", " "))
    out = []
    for r in rows:
        try:
            out.append((dt.date.fromisoformat(r["Date"]), float(r["High"]), float(r["Close"])))
        except (KeyError, ValueError):
            continue
    out.sort()
    if not out:
        raise ValueError("Leere Kursreihe")
    return out


def demo_series(sym, interval):
    rnd = random.Random(sym)
    weeks = 1200 if sym != "tsm.us" else 150
    if sym == "eurusd":
        return [(dt.date.today(), 1.17, 1.16)]
    price, d, out = 20.0, dt.date.today() - dt.timedelta(weeks=weeks), []
    drift = {"aapl.us": 0.004, "nvda.us": 0.006}.get(sym, 0.003)
    for _ in range(weeks):
        price *= 1 + rnd.gauss(drift, 0.035)
        out.append((d, price * 1.02, price))
        d += dt.timedelta(weeks=1)
    return out


def cagr(series, years):
    last_d, _, last_c = series[-1]
    target = last_d - dt.timedelta(days=round(365.25 * years))
    if series[0][0] > target:
        return None
    past = None
    for d, _, c in series:
        if d <= target:
            past = c
        else:
            break
    return None if not past else ((last_c / past) ** (1 / years) - 1) * 100


def analyze(series):
    closes = [c for _, _, c in series]
    last_d, _, last = series[-1]
    res = {"stand": last_d.isoformat(), "kurs": last, "wochen": len(closes)}
    if len(closes) >= 200:
        sma = sum(closes[-200:]) / 200
        res["linie"], res["abstand_linie"] = sma, (last / sma - 1) * 100
    else:
        res["linie"] = res["abstand_linie"] = None
    ath = max(h for _, h, _ in series)
    res["ath"], res["abstand_ath"] = ath, (last / ath - 1) * 100
    for y in (1, 5, 10, 20):
        res[f"r{y}"] = cagr(series, y)
    return res


def num(s):
    try:
        return float(s.replace(",", "."))
    except (AttributeError, ValueError):
        return None


def push(topic, title, message):
    if DEMO or not topic:
        print("PUSH (nicht gesendet):", title, "-", message)
        return
    body = json.dumps({"topic": topic, "title": title, "message": message,
                       "priority": 4, "tags": ["chart_with_downwards_trend"]}).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh/", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("Push fehlgeschlagen:", e)


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    state_file = "state_demo.json" if DEMO else "state.json"
    state = json.load(open(state_file)) if os.path.exists(state_file) else {}
    try:
        eurusd = fetch("eurusd", "d")[-1][2]
    except Exception as e:
        eurusd = None
        print("EURUSD nicht verfügbar:", e)

    stocks, errors, new_state = [], [], {}
    with open("watchlist.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            try:
                a = analyze(fetch(row["stooq"], "w"))
            except Exception as e:
                errors.append(f'{row["ticker"]}: {e}')
                new_state[row["ticker"]] = state.get(row["ticker"], False)
                continue
            usd = row["waehrung"].upper() == "USD"
            a["kurs_eur"] = a["kurs"] / eurusd if (usd and eurusd) else (a["kurs"] if not usd else None)
            a["linie_eur"] = (a["linie"] / eurusd if (usd and eurusd) else (a["linie"] if not usd else None)) if a["linie"] else None
            a["ath_eur"] = a["ath"] / eurusd if (usd and eurusd) else (a["ath"] if not usd else None)
            a.update(ticker=row["ticker"], name=row["name"], waehrung=row["waehrung"].upper(),
                     land=row["land"], sektor=row["sektor"], cap=row["cap"], stil=row["stil"],
                     div=num(row["divrendite"]), div_stand=row["div_stand"], burggraben=row["burggraben"])
            in_zone = a["abstand_linie"] is not None and abs(a["abstand_linie"]) <= ZONE
            a["in_zone"] = in_zone
            new_state[row["ticker"]] = in_zone
            if in_zone and not state.get(row["ticker"], False):
                push(topic, f'{a["name"]} an der 200-Wochen-Linie',
                     f'Abstand {a["abstand_linie"]:+.1f} %, Abstand zum Allzeithoch {a["abstand_ath"]:+.1f} %.')
            stocks.append(a)

    if not stocks:
        push(topic, "Screener: Datenabruf fehlgeschlagen", "; ".join(errors)[:300])
        sys.exit("Keine Daten abgerufen: " + "; ".join(errors))
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        push(topic, "Screener Testmeldung", f"Läuft. {len(stocks)} Werte, {sum(s['in_zone'] for s in stocks)} an der Linie.")

    data = {"erstellt": dt.datetime.now(dt.timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
            "zone": ZONE, "eurusd": eurusd, "aktien": stocks, "fehler": errors}
    os.makedirs(OUT, exist_ok=True)
    json.dump(data, open(os.path.join(OUT, "data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    open(os.path.join(OUT, "index.html"), "w", encoding="utf-8").write(html)
    json.dump(new_state, open(state_file, "w"))
    print(f"Fertig: {len(stocks)} Werte, {len(errors)} Fehler.")
