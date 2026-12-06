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
TEMPLATE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Moat-Screener</title>
<style>
:root{--bg:#f2f4f6;--card:#fff;--ink:#16222e;--mute:#5b6b7a;--line:#d9e0e6;--zone:#0e7c66;--zonebg:#d7efe8;--warn:#9a5b00}
@media(prefers-color-scheme:dark){:root{--bg:#10171d;--card:#18222b;--ink:#e6edf3;--mute:#93a3b3;--line:#2a3743;--zone:#4cc2a5;--zonebg:#173b33;--warn:#e0a24a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:760px;margin:0 auto;padding:16px 14px 40px}
h1{font-size:1.35rem;margin:6px 0 2px}.sub{color:var(--mute);font-size:.9rem;margin:0 0 14px}
nav{display:flex;gap:6px;margin-bottom:12px}
nav button{flex:1;padding:10px 6px;border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:8px;font:inherit;cursor:pointer}
nav button[aria-selected=true]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
nav button:focus-visible,summary:focus-visible{outline:3px solid var(--zone);outline-offset:2px}
details{background:var(--card);border:1px solid var(--line);border-radius:8px;margin-bottom:8px}
summary{list-style:none;padding:12px 14px;cursor:pointer}summary::-webkit-details-marker{display:none}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.nm{font-weight:600}.tk{color:var(--mute);font-size:.85rem;margin-left:6px}
.ab{font-weight:600}.ab.in{color:var(--zone)}
.gauge{position:relative;height:8px;margin:12px 0 4px;background:var(--line);border-radius:4px}
.gauge .z{position:absolute;left:41.67%;width:16.66%;top:0;bottom:0;background:var(--zone);opacity:.35}
.gauge .m{position:absolute;top:-3px;width:4px;height:14px;margin-left:-2px;background:var(--ink);border-radius:2px}
.scale{display:flex;justify-content:space-between;color:var(--mute);font-size:.72rem}
.det{padding:0 14px 14px;display:grid;grid-template-columns:1fr 1fr;gap:8px 14px;font-size:.92rem}
.det div span{display:block;color:var(--mute);font-size:.78rem}
.note{color:var(--mute);font-size:.88rem}.err{color:var(--warn)}
.empty{padding:18px;border:1px dashed var(--line);border-radius:8px;color:var(--mute)}
@media(prefers-reduced-motion:no-preference){.gauge .m{transition:left .3s}}
</style></head><body><main>
<h1>Moat-Screener</h1><p class="sub" id="sub"></p>
<nav role="tablist"><button role="tab" data-t="zone">An der Linie</button><button role="tab" data-t="all">Alle Werte</button><button role="tab" data-t="info">Hinweise</button></nav>
<section id="out"></section></main>
<script>
const D=__DATA__;
const f=(v,d=1)=>v==null?'–':v.toLocaleString('de-DE',{minimumFractionDigits:d,maximumFractionDigits:d});
const p=(v,d=1)=>v==null?'–':(v>0?'+':'')+f(v,d)+' %';
const e=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const open_=s=>s?e(s):'<span class="note">offen</span>';
function money(a,k){const eur=a[k+'_eur'],raw=a[k];if(raw==null)return '–';
 return eur!=null&&a.waehrung==='USD'?f(eur,2)+' € ('+f(raw,2)+' USD)':f(raw,2)+' '+e(a.waehrung)}
function row(a){const x=a.abstand_linie;const pos=x==null?50:50+Math.max(-30,Math.min(30,x))/30*50;
 const lab=x==null?'zu wenig Historie':(a.in_zone?'an der Linie':(x<0?'unter der Zone':'über der Zone'));
 return `<details><summary><div class="top"><div><span class="nm">${e(a.name)}</span><span class="tk">${e(a.ticker)}</span></div>
 <div class="ab ${a.in_zone?'in':''}">${p(x)} · ${lab}</div></div>
 <div class="gauge"><div class="z"></div><div class="m" style="left:${pos}%"></div></div>
 <div class="scale"><span>−30 %</span><span>200-Wochen-Linie</span><span>+30 %</span></div></summary>
 <div class="det">
 <div><span>Kurs</span>${money(a,'kurs')}</div><div><span>200-Wochen-Linie</span>${money(a,'linie')}</div>
 <div><span>Abstand zum Allzeithoch</span>${p(a.abstand_ath)}<br>Hoch: ${money(a,'ath')}</div><div><span>Kursstand</span>${e(a.stand)}</div>
 <div><span>Kursrendite p.a. 1 / 5 Jahre</span>${p(a.r1)} / ${p(a.r5)}</div><div><span>Kursrendite p.a. 10 / 20 Jahre</span>${p(a.r10)} / ${p(a.r20)}</div>
 <div><span>Land</span>${open_(a.land)}</div><div><span>Sektor</span>${open_(a.sektor)}</div>
 <div><span>Größe</span>${open_(a.cap)}</div><div><span>Stil</span>${open_(a.stil)}</div>
 <div><span>Dividendenrendite</span>${a.div==null?'<span class="note">offen</span>':f(a.div,2)+' % ('+e(a.div_stand)+')'}</div>
 <div><span>Burggraben</span>${open_(a.burggraben)}</div></div></details>`}
const sortAbs=l=>[...l].sort((a,b)=>(a.abstand_linie==null)-(b.abstand_linie==null)||Math.abs(a.abstand_linie)-Math.abs(b.abstand_linie));
function show(t){document.querySelectorAll('nav button').forEach(b=>b.setAttribute('aria-selected',b.dataset.t===t));
 const o=document.getElementById('out');
 if(t==='info'){o.innerHTML=`<p class="note">Kurse: Stooq (Wochenkurse, Kursrendite ohne Dividenden, Allzeithoch auf Basis der Wochenhochs). Die 200-Wochen-Linie ist der Durchschnitt der letzten 200 Wochenschlusskurse in der Handelswährung. Beträge in Euro, dahinter in Klammern USD; Linie und Allzeithoch werden mit dem heutigen EUR/USD-Kurs umgerechnet (nur Näherung, die Berechnung selbst läuft in USD). Aktueller EUR/USD-Kurs${D.eurusd?' ('+f(D.eurusd,4)+')':''}. Felder mit „offen“ sind noch nicht geprüft. Keine Anlageberatung.</p>
 ${D.fehler.length?'<p class="err">Abruffehler: '+D.fehler.map(e).join('; ')+'</p>':'<p class="note">Keine Abruffehler.</p>'}`;return}
 const l=t==='zone'?sortAbs(D.aktien.filter(a=>a.in_zone)):sortAbs(D.aktien);
 o.innerHTML=l.length?l.map(row).join(''):'<div class="empty">Heute ist kein Wert innerhalb von ±'+D.zone+' % um die 200-Wochen-Linie. Alle Werte findest du unter „Alle Werte“.</div>'}
document.getElementById('sub').textContent='Stand '+D.erstellt+' · '+D.aktien.length+' Werte · '+D.aktien.filter(a=>a.in_zone).length+' an der Linie';
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.t));show(D.aktien.some(a=>a.in_zone)?'zone':'all');
</script></body></html>"""
# --- Datenquelle: erst Yahoo Finance, bei Fehler Stooq ---
import time, urllib.error

_old_fetch = fetch  # bisherige Stooq-Funktion


def _yahoo_symbol(sym):
    if sym == "eurusd":
        return "EURUSD=X"
    return sym[:-3].upper() if sym.endswith(".us") else sym.upper()


def _yahoo(sym, interval):
    wk = interval == "w"
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + _yahoo_symbol(sym)
           + "?range=" + ("max" if wk else "5d") + "&interval=" + ("1wk" if wk else "1d"))
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                             "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
               "Accept": "application/json"}
    last = "unbekannt"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                res = json.loads(r.read().decode("utf-8"))["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            out = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date(), h, c)
                   for t, h, c in zip(res["timestamp"], q["high"], q["close"])
                   if h is not None and c is not None]
            if not out:
                raise ValueError("leere Antwort")
            return out
        except urllib.error.HTTPError as e:
            last = "HTTP " + str(e.code)
        except Exception as e:
            last = str(e)[:60]
        time.sleep(2 * (attempt + 1))
    raise ValueError("Yahoo " + last)


def fetch(sym, interval):
    if DEMO:
        return demo_series(sym, interval)
    fehler = []
    try:
        time.sleep(1)
        return _yahoo(sym, interval)
    except Exception as e:
        fehler.append(str(e))
    try:
        return _old_fetch(sym, interval)
    except Exception as e:
        fehler.append("Stooq " + ("keine Daten" if "Keine Kursdaten" in str(e) else str(e)[:40]))
    raise ValueError(" / ".join(fehler))


# --- Suchfeld und alphabetische Sortierung ---
def _ersetze(alt, neu):
    global TEMPLATE
    if alt not in TEMPLATE:
        raise SystemExit("Vorlage passt nicht: " + alt[:50])
    TEMPLATE = TEMPLATE.replace(alt, neu, 1)


_ersetze("</style>",
         "#q{width:100%;margin:0 0 12px;padding:11px 12px;border:1px solid var(--line);"
         "border-radius:8px;background:var(--card);color:var(--ink);font:inherit}</style>")
_ersetze('<section id="out"></section>',
         '<input id="q" type="search" placeholder="Suche: Name oder K\u00fcrzel, z. B. Amazon oder AMZN" '
         'autocomplete="off"><section id="out"></section>')
_ersetze("const sortAbs=l=>[...l].sort((a,b)=>(a.abstand_linie==null)-(b.abstand_linie==null)"
         "||Math.abs(a.abstand_linie)-Math.abs(b.abstand_linie));",
         "const sortAbs=l=>[...l].sort((a,b)=>a.name.localeCompare(b.name,'de',{sensitivity:'base'}));")
_ersetze("const l=t==='zone'?sortAbs(D.aktien.filter(a=>a.in_zone)):sortAbs(D.aktien);",
         "const qv=(document.getElementById('q').value||'').trim().toLowerCase();"
         "const l=sortAbs((t==='zone'?D.aktien.filter(a=>a.in_zone):D.aktien)"
         ".filter(a=>!qv||a.name.toLowerCase().includes(qv)||a.ticker.toLowerCase().includes(qv)));")
_ersetze("'<div class=\"empty\">Heute ist kein Wert innerhalb von \u00b1'+D.zone+' % um die 200-Wochen-Linie. "
         "Alle Werte findest du unter \u201eAlle Werte\u201c.</div>'",
         "'<div class=\"empty\">'+(qv?'Kein Treffer f\u00fcr \u201e'+e(qv)+'\u201c.':"
         "'Heute ist kein Wert innerhalb von \u00b1'+D.zone+' % um die 200-Wochen-Linie. "
         "Alle Werte findest du unter \u201eAlle Werte\u201c.')+'</div>'")
_ersetze("document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.t));",
         "document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.t));"
         "document.getElementById('q').oninput=()=>{const c=document.querySelector('nav button[aria-selected=true]').dataset.t;"
         "show(c==='zone'||c==='info'?'all':c)};")


# --- Korrektur: echte Wochenkurse anfordern und prüfen ---
def _yahoo(sym, interval):
    wk = interval == "w"
    now = int(time.time())
    if wk:
        query = "?period1=" + str(now - 26 * 366 * 86400) + "&period2=" + str(now) + "&interval=1wk"
    else:
        query = "?range=5d&interval=1d"
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + _yahoo_symbol(sym) + query
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                             "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
               "Accept": "application/json"}
    last = "unbekannt"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                res = json.loads(r.read().decode("utf-8"))["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            out = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date(), h, c)
                   for t, h, c in zip(res["timestamp"], q["high"], q["close"])
                   if h is not None and c is not None]
            if not out:
                raise ValueError("leere Antwort")
            if wk and len(out) > 2:
                abstaende = sorted((out[i + 1][0] - out[i][0]).days for i in range(len(out) - 1))
                if abstaende[len(abstaende) // 2] > 9:
                    raise ValueError("keine Wochenkurse")
            return out
        except urllib.error.HTTPError as e:
            last = "HTTP " + str(e.code)
        except Exception as e:
            last = str(e)[:60]
        time.sleep(2 * (attempt + 1))
    raise ValueError("Yahoo " + last)


# --- Suchfeld und alphabetische Sortierung ---
def _ersetze(alt, neu):
    global TEMPLATE
    if alt not in TEMPLATE:
        raise SystemExit("Vorlage passt nicht: " + alt[:50])
    TEMPLATE = TEMPLATE.replace(alt, neu, 1)


_ersetze("</style>",
         "#q{width:100%;margin:0 0 12px;padding:11px 12px;border:1px solid var(--line);"
         "border-radius:8px;background:var(--card);color:var(--ink);font:inherit}</style>")
_ersetze('<section id="out"></section>',
         '<input id="q" type="search" placeholder="Suche: Name oder K\u00fcrzel, z. B. Amazon oder AMZN" '
         'autocomplete="off"><section id="out"></section>')
_ersetze("const sortAbs=l=>[...l].sort((a,b)=>(a.abstand_linie==null)-(b.abstand_linie==null)"
         "||Math.abs(a.abstand_linie)-Math.abs(b.abstand_linie));",
         "const sortAbs=l=>[...l].sort((a,b)=>a.name.localeCompare(b.name,'de',{sensitivity:'base'}));")
_ersetze("const l=t==='zone'?sortAbs(D.aktien.filter(a=>a.in_zone)):sortAbs(D.aktien);",
         "const qv=(document.getElementById('q').value||'').trim().toLowerCase();"
         "const l=sortAbs((t==='zone'?D.aktien.filter(a=>a.in_zone):D.aktien)"
         ".filter(a=>!qv||a.name.toLowerCase().includes(qv)||a.ticker.toLowerCase().includes(qv)));")
_ersetze("'<div class=\"empty\">Heute ist kein Wert innerhalb von \u00b1'+D.zone+' % um die 200-Wochen-Linie. "
         "Alle Werte findest du unter \u201eAlle Werte\u201c.</div>'",
         "'<div class=\"empty\">'+(qv?'Kein Treffer f\u00fcr \u201e'+e(qv)+'\u201c.':"
         "'Heute ist kein Wert innerhalb von \u00b1'+D.zone+' % um die 200-Wochen-Linie. "
         "Alle Werte findest du unter \u201eAlle Werte\u201c.')+'</div>'")
_ersetze("document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.t));",
         "document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.t));"
         "document.getElementById('q').oninput=()=>{const c=document.querySelector('nav button[aria-selected=true]').dataset.t;"
         "show(c==='zone'||c==='info'?'all':c)};")


if __name__ == "__main__":
    main()
