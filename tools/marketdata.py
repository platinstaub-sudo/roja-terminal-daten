#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Roja-Terminal – externe Marktdaten-Datei (marketdata.json)
(c) by Roja 2026

Erzeugt eine kompakte JSON-Datei je Symbol aus dem Universum der App
(S&P 500, Nasdaq-100, DAX, MDAX, SDAX, TecDAX, Depot). Quellen: Yahoo Finance (inoffiziell, verzögert,
kostenlos, ohne API-Key): v8 chart (Tages-OHLC) und v10 quoteSummary
(Fundamentaldaten, Analysten-Kursziel, Ratings, EPS-Revisionen, Quartalstermin).
Stooq dient nur als Chart-Fallback, wenn Yahoo gar keine Tageskerzen liefert.

Kursreihen werden vor der Ausgabe geprüft (check_history_quality): über 20 %
identische Schlusskurse, über 30 % Tage ohne Volumen (nur Aktien) oder ein
Tagessprung über 40 % ohne echten Vorgänger gelten als unbrauchbar. Dann greift
die im Universum hinterlegte Ersatzlinie "historyFrom" (Kerzen, Kurs, Währung
und priceSource von dort; Fundamentaldaten weiter vom Original), sonst wird die
Historie weggelassen und in errors.history sowie historyCheck vermerkt.

Ablauf eines Laufs:
  1. Rohdaten je Symbol abrufen und in cache/ ablegen (gzip). Innerhalb von
     --cache-hours wird der Cache wiederverwendet -> ein abgebrochener Lauf
     setzt beim nächsten Start fort, ein zweiter Lauf am selben Tag ist
     sofort fertig.
  2. Aus dem Cache die Zieldatei bauen (auch ohne Netz: --no-fetch).
  3. Datei atomar schreiben, Zeitstempel + Abdeckungsstatistik ausgeben.

Beispiel:
  python3 marketdata.py                # Abruf (mit Cache) + Bau + Schreiben
  python3 marketdata.py --no-fetch     # nur aus Cache neu bauen
  python3 marketdata.py --limit 5      # kleiner Testlauf
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import math
import os
import random
import sys
import threading
import time
import urllib.parse

import requests

import news as newsmod

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_UNIVERSE = os.path.join(ROOT, "universe.json")
DEFAULT_OUT = os.path.join(ROOT, "marketdata.json")
DEFAULT_CACHE = os.path.join(ROOT, "cache")

SCHEMA_ID = "roja-terminal-marktdaten/1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

CHART_URLS = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
    "https://query2.finance.yahoo.com/v8/finance/chart/{sym}",
)
SUMMARY_URL = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}"
CRUMB_URL = "https://query2.finance.yahoo.com/v1/test/getcrumb"
COOKIE_URL = "https://fc.yahoo.com"

SUMMARY_MODULES = ",".join([
    "price", "summaryDetail", "defaultKeyStatistics", "financialData",
    "earningsTrend", "upgradeDowngradeHistory", "calendarEvents",
    "recommendationTrend",
])

PRICE_SOURCE_YAHOO = "Yahoo Finance Chart (inoffiziell, verzögert)"
PRICE_SOURCE_STOOQ = "Stooq (Fallback, Tageskerzen)"
PRICE_SOURCE_REPLACED = ("Yahoo Finance Chart {alt} (Ersatzreihe; "
                         "Originalreihe {sym} unbrauchbar)")

# Prüfung kaputter Kursreihen (Schwellen laut Vorgabe)
HISTORY_FLAT_MAX = 0.20        # Anteil identischer Schlusskurse
HISTORY_ZEROVOL_MAX = 0.30     # Anteil Tage mit Volumen 0 (nur Aktien, nicht ETFs/Indizes)
HISTORY_JUMP_MAX = 0.40        # einzelner Tagessprung
HISTORY_JUMP_GAP_DAYS = 7      # Vorgänger fehlt: mehr als so viele Tage Lücke
HISTORY_STALE_RUN = 3          # Vorgänger eingefroren: so viele gleiche Schlusskurse in Folge
FUND_LIKE_TYPES = ("ETF", "INDEX", "MUTUALFUND", "CURRENCY", "CRYPTOCURRENCY", "FUTURE")

# Rating-Änderungen: Zähler für 30/90 Tage, Liste nur die letzten N Tage, max. M Einträge
RATINGS_LIST_DAYS = 60
RATINGS_MAX = 5
EST_PERIODS = ("0q", "+1q", "0y", "+1y")


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------

def log(msg: str) -> None:
    now = dt.datetime.now().strftime("%H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def epoch_day(ts: int, gmtoffset: int = 0) -> int:
    """Handelstag als Tage seit 1970-01-01 (Datum in Börsenzeitzone)."""
    return int((int(ts) + int(gmtoffset)) // 86400)


def iso_date(day: int) -> str:
    return dt.datetime.fromtimestamp(day * 86400, dt.timezone.utc).strftime("%Y-%m-%d")


def num(v, nd: int = 4):
    """Endliche Zahl -> gerundet, sonst None."""
    if isinstance(v, bool) or v is None:
        return None
    if not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v):
        return None
    if nd == 0:
        return int(round(v))
    return round(float(v), nd)


def raw(d: dict, key: str):
    """Wert aus Yahoo-Objekt: nackte Zahl oder {raw: ...}."""
    if not isinstance(d, dict):
        return None
    v = d.get(key)
    if isinstance(v, dict):
        v = v.get("raw")
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)) and math.isfinite(v):
        return v
    return None


def first_num(*vals):
    for v in vals:
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, (int, float)) and math.isfinite(v):
            return v
    return None


def clean(d: dict) -> dict:
    """Entfernt None-Werte (fehlende Felder = keine Daten)."""
    return {k: v for k, v in d.items() if v is not None}


# --------------------------------------------------------------------------
# HTTP mit Geduld, Cache und Drosselung
# --------------------------------------------------------------------------

class Pacer:
    """Adaptive Mindestpause zwischen Anfragen (bei 429 automatisch länger)."""

    def __init__(self, base: float):
        self.base = base
        self.interval = base
        self.last = 0.0

    def wait(self) -> None:
        delta = time.time() - self.last
        if delta < self.interval:
            time.sleep(self.interval - delta + random.uniform(0, 0.15))
        self.last = time.time()

    def ok(self) -> None:
        self.interval = max(self.base, self.interval * 0.98)

    def throttled(self) -> None:
        self.interval = min(10.0, self.interval * 1.7 + 0.3)


class Yahoo:
    def __init__(self, timeout: int = 30):
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        })
        self.timeout = timeout
        self.crumb = None
        self.chart_pacer = Pacer(0.45)
        self.summary_pacer = Pacer(0.85)
        self.throttle_events = 0

    def _refresh_crumb(self) -> str:
        try:
            self.s.get(COOKIE_URL, timeout=self.timeout)
        except requests.RequestException:
            pass
        r = self.s.get(CRUMB_URL, timeout=self.timeout)
        r.raise_for_status()
        crumb = r.text.strip()
        if not crumb or "<" in crumb:
            raise RuntimeError("Yahoo: kein gültiger Crumb erhalten")
        self.crumb = crumb
        return crumb

    def _get(self, url: str, params: dict, pacer: Pacer, tries: int = 4):
        """GET mit Backoff. Rückgabe: (status, json_oder_None, fehlertext)."""
        last_err = None
        for attempt in range(tries):
            pacer.wait()
            try:
                r = self.s.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as e:
                last_err = f"Netzwerkfehler: {type(e).__name__}"
                time.sleep(5 + 5 * attempt)
                continue
            if r.status_code == 200:
                pacer.ok()
                try:
                    return 200, r.json(), None
                except ValueError:
                    return 200, None, "Antwort ist kein gültiges JSON"
            if r.status_code in (429, 999):
                self.throttle_events += 1
                pacer.throttled()
                wait = [20, 45, 90, 150][min(attempt, 3)]
                last_err = f"HTTP {r.status_code} (gedrosselt)"
                log(f"    Yahoo drosselt (HTTP {r.status_code}) – warte {wait}s, Pause jetzt {pacer.interval:.1f}s")
                time.sleep(wait)
                continue
            if r.status_code in (401, 403):
                last_err = f"HTTP {r.status_code}"
                try:
                    self._refresh_crumb()
                except Exception as e:  # noqa: BLE001
                    last_err = f"HTTP {r.status_code}, Crumb-Fehler: {e}"
                time.sleep(3)
                continue
            if r.status_code >= 500:
                last_err = f"HTTP {r.status_code}"
                time.sleep(10 + 10 * attempt)
                continue
            # 404 u. ä. – dauerhaft für dieses Symbol
            return r.status_code, None, f"HTTP {r.status_code}"
        return 0, None, last_err or "unbekannter Fehler"

    def chart(self, sym: str):
        q = urllib.parse.quote(sym, safe="")
        params = {"range": "1y", "interval": "1d", "includePrePost": "false"}
        last = (0, None, "kein Versuch")
        for tpl in CHART_URLS:
            status, body, err = self._get(tpl.format(sym=q), params, self.chart_pacer)
            if status == 200 and isinstance(body, dict) and (body.get("chart") or {}).get("result"):
                return status, body, None
            last = (status, body, err)
        return last

    def summary(self, sym: str):
        if not self.crumb:
            self._refresh_crumb()
        q = urllib.parse.quote(sym, safe="")
        url = SUMMARY_URL.format(sym=q)
        params = {"modules": SUMMARY_MODULES, "crumb": self.crumb, "formatted": "false"}
        status, body, err = self._get(url, params, self.summary_pacer)
        if status == 200 and isinstance(body, dict):
            err_obj = (body.get("quoteSummary") or {}).get("error")
            if err_obj:
                return 200, None, f"Yahoo: {err_obj.get('description') or err_obj.get('code')}"
        return status, body, err


def stooq_symbol(yahoo_symbol: str) -> str | None:
    """Stooq-Tickerschema: US 'AAPL' -> 'aapl.us', 'SAP.DE' -> 'sap.de'."""
    s = yahoo_symbol.lower()
    if "." in s:
        base, suf = s.rsplit(".", 1)
        if suf in ("de", "pa", "nl", "fr", "it", "es", "be", "ie", "fi", "at", "ch", "uk", "l"):
            return f"{base}.{suf}"
        return None
    return f"{s}.us"


def fetch_stooq(yahoo_symbol: str):
    """CSV-Fallback: Date,Open,High,Low,Close,Volume. Rückgabe wie chart-JSON."""
    sym = stooq_symbol(yahoo_symbol)
    if not sym:
        return None, "kein Stooq-Symbol"
    try:
        r = requests.get("https://stooq.com/q/d/l/", params={"s": sym, "i": "d"},
                         headers={"User-Agent": UA}, timeout=30)
    except requests.RequestException as e:
        return None, f"Stooq Netzwerkfehler: {type(e).__name__}"
    if r.status_code != 200 or "Date,Open" not in r.text[:200]:
        return None, f"Stooq HTTP {r.status_code} ohne Daten"
    rows = []
    for line in r.text.strip().splitlines()[1:]:
        p = line.split(",")
        if len(p) < 6:
            continue
        try:
            day = dt.datetime.strptime(p[0], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
            o, h, l, c = (float(x) for x in p[1:5])
            v = float(p[5]) if p[5] not in ("", "-") else None
        except ValueError:
            continue
        if not all(math.isfinite(x) and x > 0 for x in (o, h, l, c)):
            continue
        rows.append((int(day.timestamp()), o, h, l, c, v))
    if not rows:
        return None, "Stooq lieferte keine verwertbaren Kerzen"
    rows = rows[-300:]
    return {
        "chart": {"result": [{
            "meta": {"symbol": yahoo_symbol, "currency": None, "exchangeName": None,
                     "fullExchangeName": None, "gmtoffset": 0,
                     "regularMarketPrice": rows[-1][4], "regularMarketTime": rows[-1][0]},
            "timestamp": [r[0] for r in rows],
            "indicators": {"quote": [{
                "open": [r[1] for r in rows], "high": [r[2] for r in rows],
                "low": [r[3] for r in rows], "close": [r[4] for r in rows],
                "volume": [r[5] for r in rows],
            }]},
        }]},
        "_stooq": True,
    }, None


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------

def cache_path(cache_dir: str, kind: str, sym: str) -> str:
    safe = sym.replace("/", "_")
    return os.path.join(cache_dir, kind, f"{safe}.json.gz")


def cache_read(cache_dir: str, kind: str, sym: str, max_age_h: float | None):
    p = cache_path(cache_dir, kind, sym)
    if not os.path.exists(p):
        return None
    if max_age_h is not None and max_age_h >= 0:
        age_h = (time.time() - os.path.getmtime(p)) / 3600.0
        if age_h > max_age_h:
            return None
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            obj = json.load(f)
        return obj.get("body")
    except Exception:  # noqa: BLE001
        return None


def cache_stamp(cache_dir: str, kind: str, sym: str) -> str:
    """Zeitstempel des Cache-Eintrags als ISO-UTC (für Fehlerhinweise)."""
    try:
        mt = os.path.getmtime(cache_path(cache_dir, kind, sym))
        return dt.datetime.fromtimestamp(mt, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    except OSError:
        return "unbekannt"


def cache_write(cache_dir: str, kind: str, sym: str, body) -> None:
    p = cache_path(cache_dir, kind, sym)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump({"fetchedAt": int(time.time()), "body": body}, f, separators=(",", ":"))
    os.replace(tmp, p)


# --------------------------------------------------------------------------
# Abrufphase
# --------------------------------------------------------------------------

def fetch_all(items, cache_dir: str, cache_hours: float, limit: int | None,
              skip_summary: bool = False) -> dict:
    yahoo = Yahoo()
    stats = {"chart": 0, "chart_cached": 0, "chart_fail": 0, "chart_stooq": 0,
             "chart_alt": 0, "chart_alt_cached": 0, "chart_alt_fail": 0,
             "summary": 0, "summary_cached": 0, "summary_fail": 0}
    todo = items[:limit] if limit else items
    errors = {}
    t0 = time.time()
    for i, it in enumerate(todo, 1):
        sym = it["yahooSymbol"]
        # --- Chart
        body = cache_read(cache_dir, "chart", sym, cache_hours)
        if body is not None:
            stats["chart_cached"] += 1
        else:
            status, body, err = yahoo.chart(sym)
            if status == 200 and isinstance(body, dict) and (body.get("chart") or {}).get("result"):
                cache_write(cache_dir, "chart", sym, body)
                stats["chart"] += 1
            else:
                # Stooq-Fallback versuchen
                sbody, serr = fetch_stooq(sym)
                if sbody is not None:
                    cache_write(cache_dir, "chart_stooq", sym, sbody)
                    stats["chart_stooq"] += 1
                    body = sbody
                else:
                    stats["chart_fail"] += 1
                    err_txt = err or serr or "kein Ergebnis"
                    if cache_read(cache_dir, "chart", sym, None) is not None:
                        err_txt += "; Daten aus Cache (Abruf " + cache_stamp(cache_dir, "chart", sym) + ")"
                    errors.setdefault(sym, {})["chart"] = err_txt
                    body = None
        # --- quoteSummary
        if not skip_summary:
            sbody = cache_read(cache_dir, "qs", sym, cache_hours)
            if sbody is not None:
                stats["summary_cached"] += 1
            else:
                status, sbody, serr = yahoo.summary(sym)
                res = None
                if isinstance(sbody, dict):
                    res = (sbody.get("quoteSummary") or {}).get("result")
                if status == 200 and res:
                    cache_write(cache_dir, "qs", sym, sbody)
                    stats["summary"] += 1
                else:
                    stats["summary_fail"] += 1
                    err_txt = serr or "kein Ergebnis"
                    if cache_read(cache_dir, "qs", sym, None) is not None:
                        err_txt += "; Daten aus Cache (Abruf " + cache_stamp(cache_dir, "qs", sym) + ")"
                    errors.setdefault(sym, {})["summary"] = err_txt
        if i % 25 == 0 or i == len(todo):
            el = time.time() - t0
            log(f"  Abruf {i}/{len(todo)} · chart neu {stats['chart']} cache {stats['chart_cached']} "
                f"fehlt {stats['chart_fail']} · summary neu {stats['summary']} cache {stats['summary_cached']} "
                f"fehlt {stats['summary_fail']} · {el/60:.1f} min · Pause {yahoo.summary_pacer.interval:.2f}s")
    # --- Ersatzlinien (historyFrom): nur Chart, kein quoteSummary
    seen = {it["yahooSymbol"] for it in todo}
    alts = []
    for it in todo:
        a = it.get("historyFrom")
        if a and a not in seen:
            seen.add(a)
            alts.append(a)
    for a in alts:
        if cache_read(cache_dir, "chart", a, cache_hours) is not None:
            stats["chart_alt_cached"] += 1
            continue
        status, body, err = yahoo.chart(a)
        if status == 200 and isinstance(body, dict) and (body.get("chart") or {}).get("result"):
            cache_write(cache_dir, "chart", a, body)
            stats["chart_alt"] += 1
        else:
            stats["chart_alt_fail"] += 1
            errors.setdefault(a, {})["chart"] = "Ersatzreihe: " + (err or "kein Ergebnis")
    if alts:
        log(f"Ersatzlinien: {len(alts)} · neu {stats['chart_alt']} · Cache {stats['chart_alt_cached']} · "
            f"fehlgeschlagen {stats['chart_alt_fail']}")
    stats["throttle_events"] = yahoo.throttle_events
    stats["errors"] = errors
    return stats


# --------------------------------------------------------------------------
# Bauphase
# --------------------------------------------------------------------------

def is_partial_last_bar(meta: dict, last_day: int, stooq: bool = False,
                        now: int | None = None) -> bool:
    """True, wenn der letzte Balken ein angefangener Handelstag ist (SF-005).

    Börsenneutral: regularMarketTime liegt im laufenden Handelsfenster
    (currentTradingPeriod.regular.start <= regularMarketTime < end) und der
    letzte Balken gehoert zu diesem Handelstag. Ohne Handelsfenster konservativ:
    Balkentag (Börsenzeit, gmtoffset) == Tag von regularMarketTime und
    regularMarketTime nicht auf 00:00 UTC. Stooq-Ersatzreihen nie.

    Datenkorrektur (Ledger 57, SF-005): Ein angefangener Handelstag liegt nur
    vor, wenn auch der Abrufzeitpunkt now im Handelsfenster liegt und der
    letzte Balken der heutige Tag in der Börsenzeitzone ist. Sonst haelt ein
    Abruf am Wochenende oder nach Boersenschluss einen alten vollen Schlusstag
    faelschlich fuer einen Teilbalken. Ohne Handelsfenster konservativ:
    last_day == heute (Börsenzeit). now None = aktuelle Zeit.
    """
    if stooq:
        return False
    rmt = meta.get("regularMarketTime")
    if not isinstance(rmt, (int, float)) or isinstance(rmt, bool) or rmt <= 0:
        return False
    rmt = int(rmt)
    now = int(time.time()) if now is None else int(now)
    off = int(meta.get("gmtoffset") or 0)
    heute = epoch_day(now, off)
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    start, end = reg.get("start"), reg.get("end")
    if isinstance(start, (int, float)) and isinstance(end, (int, float)):
        return (start <= rmt < end and last_day == epoch_day(rmt, off)
                and start <= now < end and last_day == heute)
    return last_day == epoch_day(rmt, off) and rmt % 86400 != 0 and last_day == heute


def parse_history(chart: dict, max_bars: int, price_dec: int = 2,
                  now: int | None = None):
    """Tageskerzen aus v8-chart (oder Stooq-Wrapper) -> kompakte Spaltenarrays.

    Rückgabe (hist, meta, partial_last): Ein angefangener Handelstag
    (partial_last True) wird NICHT in hist übernommen; hist endet mit dem
    letzten vollständigen Schluss (SF-005). now = Abrufzeitpunkt (Unix-Sekunden),
    None = aktuelle Zeit; nur wenn now im Handelsfenster liegt und der letzte
    Balken von heute ist, gilt er als Teilbalken (Ledger 57)."""
    if not isinstance(chart, dict):
        return None, {}, False
    res_list = (chart.get("chart") or {}).get("result") or []
    if not res_list:
        return None, {}, False
    res = res_list[0]
    meta = res.get("meta") or {}
    ts = res.get("timestamp") or []
    ind = res.get("indicators") or {}
    q_list = ind.get("quote") or []
    if not ts or not q_list:
        return None, meta, False
    q = q_list[0]
    o_s, h_s, l_s, c_s, v_s = (q.get(k) or [] for k in ("open", "high", "low", "close", "volume"))
    off = int(meta.get("gmtoffset") or 0)
    by_day = {}
    for i, t in enumerate(ts):
        if i >= len(c_s):
            break
        o = o_s[i] if i < len(o_s) else None
        h = h_s[i] if i < len(h_s) else None
        l = l_s[i] if i < len(l_s) else None
        c = c_s[i] if i < len(c_s) else None
        v = v_s[i] if i < len(v_s) else None
        if None in (o, h, l, c) or not all(isinstance(x, (int, float)) for x in (o, h, l, c)):
            continue
        if c <= 0 or o <= 0 or h <= 0 or l <= 0:
            continue
        day = epoch_day(t, off)
        by_day[day] = (o, h, l, c, v if isinstance(v, (int, float)) and v >= 0 else None)
    if not by_day:
        return None, meta, False
    all_days = sorted(by_day)
    partial_last = is_partial_last_bar(meta, all_days[-1], bool(chart.get("_stooq")), now=now)
    if partial_last:
        all_days = all_days[:-1]
    days = all_days[-max_bars:]
    if not days:
        return None, meta, partial_last
    if not partial_last:
        # Yahoo liefert beim laufenden (letzten) Balken gelegentlich High < Open
        # oder Low > Close. Nur dort High/Low auf Open/Close erweitern – fertige
        # Handelstage bleiben unangetastet; ein angefangener Tag wird nie geheilt.
        last = days[-1]
        o, h, l, c, v = by_day[last]
        by_day[last] = (o, max(h, o, c), min(l, o, c), c, v)
    scale = 10 ** price_dec
    t_arr, o_arr, h_arr, l_arr, c_arr, v_arr = [], [], [], [], [], []
    prev_day = days[0]
    for d in days:
        o, h, l, c, v = by_day[d]
        # Tagesabstände: t[0] = 0, t[i] = Tage seit dem vorherigen Balken
        t_arr.append(0 if d == days[0] else d - prev_day)
        prev_day = d
        o_arr.append(int(round(o * scale)))
        h_arr.append(int(round(h * scale)))
        l_arr.append(int(round(l * scale)))
        c_arr.append(int(round(c * scale)))
        # Volumen in Tausend Stück (kompakt); 0 = unbekannt/kein Handel
        v_arr.append(int(round(v / 1000.0)) if v is not None else 0)
    hist = {
        "n": len(days),
        "fromDay": days[0],
        "toDay": days[-1],
        "t": t_arr, "o": o_arr, "h": h_arr, "l": l_arr, "c": c_arr, "v": v_arr,
    }
    return hist, meta, partial_last


def prev_close_from_history(hist: dict | None, partial_last: bool):
    """Letzter vollständiger Schluss aus der Historie (SF-005): bei angefangenem
    Handelstag der letzte Balken (hist endet dort), sonst der Schluss des
    vorherigen Handelstags (vorletzter Balken)."""
    if not hist:
        return None
    c = hist.get("c") or []
    if partial_last:
        return c[-1] / 100.0 if c else None
    return c[-2] / 100.0 if len(c) >= 2 else None


def summary_quote_type(qs: dict | None) -> str | None:
    """quoteType aus quoteSummary (EQUITY, ETF, INDEX, ...), sonst None."""
    if not isinstance(qs, dict):
        return None
    res = (qs.get("quoteSummary") or {}).get("result") or []
    if not res:
        return None
    qt = ((res[0].get("price") or {}).get("quoteType") or "").strip().upper()
    return qt or None


def is_fund_like(item: dict | None, quote_type: str | None = None) -> bool:
    """ETFs, Indizes und Fonds: dort ist Volumen 0 normal (kein Ausschlussgrund)."""
    if (quote_type or "").upper() in FUND_LIKE_TYPES:
        return True
    name = ((item or {}).get("name") or "").lower()
    return any(w in name for w in (" etf", "etf ", "index", "fonds"))


def check_history_quality(hist: dict | None, item: dict | None = None,
                          quote_type: str | None = None) -> list[dict]:
    """Kaputte Kursreihe erkennen. Rückgabe: Liste der Befunde {"rule","detail"};
    leere Liste = Reihe gilt als brauchbar.

    Regeln (auf den gespeicherten Spaltenarrays, Kurse in Cent, v in Tausend):
      flat    – über 20 % der Schlusskurse identisch: entweder entfallen mehr als
                20 % aller Tage auf denselben Schlusskurs oder mehr als 20 % der
                Tagespaare sind unverändert (eingefrorene Kursreihe)
      zerovol – über 30 % der Tage ohne Volumen (nur Aktien, nicht ETFs/Indizes)
      jump    – einzelner Tagessprung über 40 % ohne echten Vorgänger
                (Lücke von mehr als 7 Tagen oder Vorgänger selbst eingefroren)
    """
    findings: list[dict] = []
    if not hist or hist.get("n", 0) < 2:
        return [{"rule": "empty", "detail": "zu wenige Kurse"}]
    c = hist["c"]
    v = hist["v"]
    t = hist["t"]
    n = hist["n"]
    pairs = n - 1
    same = sum(1 for i in range(1, n) if c[i] == c[i - 1])
    flat_pairs = same / pairs if pairs else 0.0
    counts: dict = {}
    for x in c:
        counts[x] = counts.get(x, 0) + 1
    top_price, top_n = max(counts.items(), key=lambda kv: kv[1])
    top_share = top_n / n
    if max(flat_pairs, top_share) > HISTORY_FLAT_MAX:
        findings.append({
            "rule": "flat",
            "detail": (f"{max(flat_pairs, top_share) * 100:.0f} % identische Schlusskurse "
                       f"({top_n} von {n} Tagen bei {top_price / 100:.2f}, "
                       f"{same} von {pairs} Tagen unverändert, {len(counts)} verschiedene Kurse)"),
        })
    if not is_fund_like(item, quote_type):
        zero = sum(1 for x in v if x == 0)
        if n and zero / n > HISTORY_ZEROVOL_MAX:
            findings.append({
                "rule": "zerovol",
                "detail": f"{zero} von {n} Tagen ohne Volumen ({zero / n * 100:.0f} %)",
            })
    for i in range(1, n):
        if c[i - 1] <= 0:
            continue
        move = c[i] / c[i - 1] - 1.0
        if abs(move) <= HISTORY_JUMP_MAX:
            continue
        gap = t[i] if i < len(t) else 1
        stale = i >= HISTORY_STALE_RUN and len(set(c[i - HISTORY_STALE_RUN:i])) == 1
        if gap > HISTORY_JUMP_GAP_DAYS or stale:
            why = (f"Lücke von {gap} Tagen" if gap > HISTORY_JUMP_GAP_DAYS
                   else "Vorgänger selbst eingefroren")
            findings.append({
                "rule": "jump",
                "detail": (f"Tagessprung {c[i - 1] / 100:.2f} -> {c[i] / 100:.2f} "
                           f"({move * 100:+.0f} %) ohne echten Vorgänger ({why})"),
            })
            break
    return findings


def parse_summary(qs: dict):
    """quoteSummary-Module -> flache Felder (None = keine Daten)."""
    out: dict = {}
    if not isinstance(qs, dict):
        return out, {}
    res_list = (qs.get("quoteSummary") or {}).get("result") or []
    if not res_list:
        return out, {}
    res = res_list[0]
    price = res.get("price") or {}
    sd = res.get("summaryDetail") or {}
    ks = res.get("defaultKeyStatistics") or {}
    fd = res.get("financialData") or {}
    trend = (res.get("earningsTrend") or {}).get("trend") or []
    cal = res.get("calendarEvents") or {}
    rec = (res.get("recommendationTrend") or {}).get("trend") or []
    hist = (res.get("upgradeDowngradeHistory") or {}).get("history") or []

    fin_cur = fd.get("financialCurrency") or sd.get("currency") or price.get("currency")

    # --- Bewertung / Fundamentaldaten
    out.update({
        "marketCap": num(first_num(raw(price, "marketCap"), raw(sd, "marketCap")), 0),
        "enterpriseValue": num(raw(ks, "enterpriseValue"), 0),
        "trailingPE": num(raw(sd, "trailingPE"), 2),
        "forwardPE": num(first_num(raw(sd, "forwardPE"), raw(ks, "forwardPE")), 2),
        "pegRatio": num(raw(ks, "pegRatio"), 2),
        "priceToBook": num(raw(ks, "priceToBook"), 2),
        "priceToSales": num(raw(sd, "priceToSalesTrailing12Months"), 2),
        "trailingEps": num(raw(ks, "trailingEps"), 4),
        "forwardEps": num(raw(ks, "forwardEps"), 4),
        "bookValue": num(raw(ks, "bookValue"), 2),
        "totalRevenue": num(raw(fd, "totalRevenue"), 0),
        "grossProfits": num(raw(fd, "grossProfits"), 0),
        "ebitda": num(raw(fd, "ebitda"), 0),
        "netIncome": num(raw(ks, "netIncomeToCommon"), 0),
        "freeCashflow": num(raw(fd, "freeCashflow"), 0),
        "operatingCashflow": num(raw(fd, "operatingCashflow"), 0),
        "revenueGrowth": num(raw(fd, "revenueGrowth"), 4),
        "earningsGrowth": num(raw(fd, "earningsGrowth"), 4),
        "earningsQuarterlyGrowth": num(raw(ks, "earningsQuarterlyGrowth"), 4),
        "profitMargins": num(raw(fd, "profitMargins"), 4),
        "operatingMargins": num(raw(fd, "operatingMargins"), 4),
        "grossMargins": num(raw(fd, "grossMargins"), 4),
        "returnOnEquity": num(raw(fd, "returnOnEquity"), 4),
        "returnOnAssets": num(raw(fd, "returnOnAssets"), 4),
        "debtToEquity": num(raw(fd, "debtToEquity"), 2),
        "currentRatio": num(raw(fd, "currentRatio"), 2),
        "beta": num(first_num(raw(sd, "beta"), raw(ks, "beta")), 2),
        "sharesOutstanding": num(raw(ks, "sharesOutstanding"), 0),
        "floatShares": num(raw(ks, "floatShares"), 0),
        "averageVolume": num(raw(sd, "averageVolume"), 0),
        "financialCurrency": fin_cur,
    })

    # --- Dividende (Rendite in Prozent, wie DividendInfo.yieldPct)
    raw_yield = first_num(raw(sd, "dividendYield"), raw(sd, "trailingAnnualDividendYield"))
    yield_pct = None
    if raw_yield is not None and raw_yield >= 0:
        # Yahoo liefert den Anteil (0.023 = 2,3 %); Werte > 1 gelten als bereits Prozent.
        yield_pct = raw_yield * 100.0 if raw_yield <= 1.0 else raw_yield
        if not (0 <= yield_pct <= 30):
            yield_pct = None
    ex_div = first_num(raw(cal, "exDividendDate"), raw(sd, "exDividendDate"))
    div_date = raw(cal, "dividendDate")
    out.update({
        "dividendYieldPct": num(yield_pct, 3),
        "dividendRate": num(first_num(raw(sd, "dividendRate"), raw(sd, "trailingAnnualDividendRate")), 4),
        "payoutRatio": num(raw(sd, "payoutRatio"), 4),
        "exDividendDate": int(ex_div) if ex_div and ex_div > 0 else None,
        "dividendDate": int(div_date) if div_date and div_date > 0 else None,
    })

    # --- Analysten: Kursziel + Konsens
    target = first_num(raw(fd, "targetMeanPrice"))
    out.update({
        "targetPrice": num(target if target and target > 0 else None, 2),
        "targetMedian": num(raw(fd, "targetMedianPrice"), 2),
        "targetHigh": num(raw(fd, "targetHighPrice"), 2),
        "targetLow": num(raw(fd, "targetLowPrice"), 2),
        "targetCurrency": fin_cur if target else None,
        "analystCount": num(raw(fd, "numberOfAnalystOpinions"), 0),
        "recommendationKey": (fd.get("recommendationKey") or "").strip().lower() or None,
        "recommendationMean": num(raw(fd, "recommendationMean"), 2),
    })
    cur_rec = next((r for r in rec if r.get("period") == "0m"), rec[0] if rec else None)
    if cur_rec:
        out.update({
            "strongBuy": num(cur_rec.get("strongBuy"), 0),
            "buy": num(cur_rec.get("buy"), 0),
            "hold": num(cur_rec.get("hold"), 0),
            "sell": num(cur_rec.get("sell"), 0),
            "strongSell": num(cur_rec.get("strongSell"), 0),
            "ratingsPeriod": cur_rec.get("period"),
        })

    # --- Schätzungen + EPS-Revisionen je Periode (0q, +1q, 0y, +1y)
    estimates = {}
    for t in trend:
        p = t.get("period")
        if p not in EST_PERIODS:
            continue
        ee = t.get("earningsEstimate") or {}
        tr = t.get("epsTrend") or {}
        rv = t.get("epsRevisions") or {}
        e = clean({
            "endDate": t.get("endDate"),
            "eps": num(raw(ee, "avg"), 4),
            "epsGrowth": num(first_num(raw(ee, "growth"), raw(t, "growth")), 4),
            "analysts": num(raw(ee, "numberOfAnalysts"), 0),
            "epsTrend": clean({
                "cur": num(raw(tr, "current"), 4),
                "d30": num(raw(tr, "30daysAgo"), 4),
                "d90": num(raw(tr, "90daysAgo"), 4),
            }) or None,
            "revUp7": num(raw(rv, "upLast7days"), 0),
            "revDown7": num(raw(rv, "downLast7Days"), 0),
            "revUp30": num(raw(rv, "upLast30days"), 0),
            "revDown30": num(raw(rv, "downLast30days"), 0),
            "revUp90": num(raw(rv, "upLast90days"), 0),
            "revDown90": num(raw(rv, "downLast90days"), 0),
        })
        if e:
            estimates[p] = e
    if estimates:
        out["estimates"] = estimates

    # --- Rating-Änderungen (Upgrades/Downgrades) der letzten 90 Tage
    now = int(time.time())
    cutoff90 = now - 90 * 86400
    cutoff30 = now - 30 * 86400
    cutoff_list = now - RATINGS_LIST_DAYS * 86400
    rows = []
    for h in hist:
        d = h.get("epochGradeDate")
        if not isinstance(d, (int, float)):
            continue
        if d < cutoff90:
            continue
        rows.append({
            "d": epoch_day(int(d)),
            "firm": (h.get("firm") or "").strip() or None,
            "from": h.get("fromGrade") or None,
            "to": h.get("toGrade") or None,
            "a": h.get("action") or None,
            "pt": num(h.get("currentPriceTarget"), 2),
            "ptPrev": num(h.get("priorPriceTarget"), 2),
        })
    rows.sort(key=lambda r: r["d"], reverse=True)
    if rows:
        out["upgrades30d"] = sum(1 for r in rows if r["a"] == "up" and r["d"] * 86400 >= cutoff30)
        out["downgrades30d"] = sum(1 for r in rows if r["a"] == "down" and r["d"] * 86400 >= cutoff30)
        out["upgrades90d"] = sum(1 for r in rows if r["a"] == "up")
        out["downgrades90d"] = sum(1 for r in rows if r["a"] == "down")
        # Nur echte Änderungen zeigen (Upgrade/Downgrade/Neubewertung oder geändertes Kursziel);
        # reine Wiederholungen („main“/„reit“ ohne Zieländerung) sind Rauschen.
        changes = [r for r in rows
                   if r["d"] * 86400 >= cutoff_list
                   and (r["a"] in ("up", "down", "init")
                        or (r.get("pt") is not None and r.get("ptPrev") is not None and r["pt"] != r["ptPrev"]))]
        if changes:
            out["ratings"] = [clean(r) for r in changes[:RATINGS_MAX]]

    # --- Quartalstermin
    earn = cal.get("earnings") or {}
    edates = earn.get("earningsDate") or []
    ed_nums = sorted(int(x["raw"]) for x in edates if isinstance(x, dict) and isinstance(x.get("raw"), (int, float)))
    if not ed_nums:
        ed_nums = sorted(int(x) for x in edates if isinstance(x, (int, float)))
    if ed_nums:
        out["earningsDate"] = ed_nums[0]
        if len(ed_nums) > 1:
            out["earningsDateEnd"] = ed_nums[-1]
        if isinstance(earn.get("isEarningsDateEstimate"), bool):
            out["earningsDateIsEstimate"] = earn.get("isEarningsDateEstimate")
    return out, {"price": price, "summaryDetail": sd}


def build_symbol(item: dict, chart: dict | None, qs: dict | None, max_bars: int, now: int,
                 alt_chart: dict | None = None, alt_symbol: str | None = None) -> dict:
    """Datensatz je Symbol. Ist alt_chart gesetzt, kommen Kerzen, Kurs, Währung und
    Börse aus der Ersatzreihe (historyFrom); Fundamentaldaten bleiben vom Original."""
    sym = item["symbol"]
    replaced = alt_chart is not None
    hist, meta, partial_last = (None, {}, False)
    if alt_chart is not None:
        hist, meta, partial_last = parse_history(alt_chart, max_bars, price_dec=2, now=now)
    elif chart:
        hist, meta, partial_last = parse_history(chart, max_bars, price_dec=2, now=now)
    sum_fields, extra = parse_summary(qs)
    pmeta = extra.get("price") or {}

    out = {"symbol": sym, "name": item.get("name")}

    market_time = int(meta["regularMarketTime"]) if isinstance(meta.get("regularMarketTime"), (int, float)) else None
    if replaced:
        prev_close = prev_close_from_history(hist, partial_last)
        out.update(clean({
            "currency": meta.get("currency"),
            "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
            "priceSource": PRICE_SOURCE_REPLACED.format(alt=alt_symbol, sym=sym),
            "historyFrom": alt_symbol,
            "price": num(meta.get("regularMarketPrice"), 2),
            "prevClose": num(prev_close, 2),
            "open": num(meta.get("regularMarketOpen"), 2),
            "dayHigh": num(meta.get("regularMarketDayHigh"), 2),
            "dayLow": num(meta.get("regularMarketDayLow"), 2),
            "volume": num(meta.get("regularMarketVolume"), 0),
            "marketTime": market_time,
            "intraday": bool(partial_last),
            "intradayTime": market_time if partial_last else None,
            "week52High": num(meta.get("fiftyTwoWeekHigh"), 2),
            "week52Low": num(meta.get("fiftyTwoWeekLow"), 2),
        }))
        if not out.get("price") and hist:
            out["price"] = round(hist["c"][-1] / 100.0, 2)
        if hist:
            out["history"] = hist
        out.update(clean(sum_fields))
        return out

    # --- Kurs / Börse / Währung
    stooq = bool(chart and chart.get("_stooq"))
    sd = extra.get("summaryDetail") or {}
    currency = meta.get("currency") or pmeta.get("currency")
    exchange = meta.get("fullExchangeName") or meta.get("exchangeName") or pmeta.get("exchangeName")
    # Vortagesschluss (SF-005): immer der letzte vollständige Schluss aus der
    # Historie (bei angefangenem Handelstag der letzte Balken, sonst der
    # vorletzte). Nur ohne Historie gilt der Rückfall auf quoteSummary;
    # chartPreviousClose im v8-chart ist der Schluss VOR dem Abfragezeitraum.
    prev_close = prev_close_from_history(hist, partial_last)
    if prev_close is None and not hist:
        prev_close = first_num(raw(pmeta, "regularMarketPreviousClose"), raw(pmeta, "previousClose"),
                               raw(sd, "previousClose"), raw(sd, "regularMarketPreviousClose"))
    out.update(clean({
        "currency": currency,
        "exchange": exchange,
        "priceSource": (PRICE_SOURCE_STOOQ if stooq else PRICE_SOURCE_YAHOO) if hist else None,
        "price": num(first_num(meta.get("regularMarketPrice"), raw(pmeta, "regularMarketPrice")), 2),
        "prevClose": num(prev_close, 2),
        "open": num(first_num(meta.get("regularMarketOpen"), raw(pmeta, "regularMarketOpen")), 2),
        "dayHigh": num(first_num(meta.get("regularMarketDayHigh"), raw(pmeta, "regularMarketDayHigh")), 2),
        "dayLow": num(first_num(meta.get("regularMarketDayLow"), raw(pmeta, "regularMarketDayLow")), 2),
        "volume": num(first_num(meta.get("regularMarketVolume"), raw(pmeta, "regularMarketVolume")), 0),
        "marketTime": market_time,
        "intraday": bool(partial_last),
        "intradayTime": market_time if partial_last else None,
        "week52High": num(first_num(meta.get("fiftyTwoWeekHigh"), raw(pmeta, "fiftyTwoWeekHigh")), 2),
        "week52Low": num(first_num(meta.get("fiftyTwoWeekLow"), raw(pmeta, "fiftyTwoWeekLow")), 2),
    }))
    if not out.get("price") and hist:
        # Letzter Schlusskurs als Preis-Fallback (in Cent gespeichert -> /100)
        out["price"] = round(hist["c"][-1] / 100.0, 2)
    if hist:
        out["history"] = hist

    out.update(clean(sum_fields))
    return out


def build(items, cache_dir: str, bars_full: int, bars_compact: int,
          full_rule: str, universe_meta: dict, fetch_errors: dict | None = None) -> tuple[dict, dict]:
    now = int(time.time())
    symbols = {}
    counts = {"symbols": 0, "withHistory": 0, "withPrice": 0, "withFundamentals": 0,
              "withValuation": 0, "withDividend": 0, "withTarget": 0, "withRatings": 0,
              "withEstimates": 0, "withEarningsDate": 0, "withNews": 0, "withNewsHigh": 0,
              "withHistoryReplaced": 0, "withHistoryDropped": 0, "withIntraday": 0, "withErrors": 0}
    missing = {"chart": [], "summary": []}
    replaced_hist: dict = {}
    dropped_hist: dict = {}
    for it in items:
        sym = it["yahooSymbol"]
        chart = cache_read(cache_dir, "chart", sym, None)
        stooq_used = False
        if chart is None:
            chart = cache_read(cache_dir, "chart_stooq", sym, None)
            stooq_used = chart is not None
        qs = cache_read(cache_dir, "qs", sym, None)
        if full_rule == "all":
            nbars = bars_full
        elif full_rule == "dax":
            nbars = bars_full if ("DAX" in (it.get("indices") or [])) else bars_compact
        elif full_rule == "dax_multi":
            nbars = bars_full if ("DAX" in (it.get("indices") or []) or len(it.get("indices") or []) > 1) else bars_compact
        else:
            nbars = bars_compact
        rec = build_symbol(it, chart, qs, nbars, now)
        if "history" not in rec and chart is not None:
            rec["errors"] = clean({"chart": "Kursdaten nicht verwertbar"})
        elif chart is None:
            rec["errors"] = clean({"chart": "kein Kursabruf (Yahoo/Stooq)"})
        if qs is None:
            rec.setdefault("errors", {})["summary"] = "kein Fundamentalabruf (Yahoo)"
        for block, msg in ((fetch_errors or {}).get(sym) or {}).items():
            rec.setdefault("errors", {})[block] = msg
        # --- Prüfung der Kursreihe: kaputte Reihe durch Ersatzlinie ersetzen oder Historie weglassen
        qtype = summary_quote_type(qs)
        findings = check_history_quality(rec.get("history"), it, qtype) if "history" in rec else []
        if findings:
            alt = it.get("historyFrom")
            alt_ok = False
            alt_note = ""
            if alt:
                alt_chart = cache_read(cache_dir, "chart", alt, None)
                if alt_chart is None:
                    alt_chart = cache_read(cache_dir, "chart_stooq", alt, None)
                if alt_chart is None:
                    alt_note = f"Ersatzreihe {alt} nicht abrufbar"
                else:
                    alt_hist, _, _ = parse_history(alt_chart, nbars, price_dec=2, now=now)
                    alt_findings = (check_history_quality(alt_hist, it, qtype) if alt_hist
                                    else [{"rule": "empty", "detail": "keine Kerzen"}])
                    if alt_hist and not alt_findings:
                        rec = build_symbol(it, chart, qs, nbars, now,
                                           alt_chart=alt_chart, alt_symbol=alt)
                        alt_ok = True
                    else:
                        alt_note = (f"Ersatzreihe {alt} ebenfalls unbrauchbar ("
                                    + "; ".join(f["detail"] for f in alt_findings) + ")")
            else:
                alt_note = "keine Ersatzreihe hinterlegt (historyFrom fehlt)"
            rules = [f["rule"] for f in findings]
            detail = "; ".join(f["detail"] for f in findings)
            if alt_ok:
                rec["historyCheck"] = {"status": "replaced", "original": sym, "used": alt,
                                       "rules": rules, "detail": detail}
                replaced_hist[sym] = alt
            else:
                rec.pop("history", None)
                rec.setdefault("errors", {})["history"] = (
                    f"Kursreihe unbrauchbar ({detail}); {alt_note}; Historie weggelassen")
                rec["historyCheck"] = {"status": "dropped", "rules": rules, "detail": detail}
                dropped_hist[sym] = detail
        symbols[sym] = rec
        counts["symbols"] += 1
        if "history" in rec:
            counts["withHistory"] += 1
        else:
            missing["chart"].append(sym)
        if rec.get("historyCheck", {}).get("status") == "replaced":
            counts["withHistoryReplaced"] += 1
        elif rec.get("historyCheck", {}).get("status") == "dropped":
            counts["withHistoryDropped"] += 1
        if "price" in rec:
            counts["withPrice"] += 1
        if rec.get("intraday"):
            counts["withIntraday"] += 1
        if any(k in rec for k in ("marketCap", "trailingPE", "profitMargins", "totalRevenue")):
            counts["withFundamentals"] += 1
        if "trailingPE" in rec or "forwardPE" in rec:
            counts["withValuation"] += 1
        if "dividendYieldPct" in rec or "dividendRate" in rec:
            counts["withDividend"] += 1
        if "targetPrice" in rec:
            counts["withTarget"] += 1
        if "ratings" in rec or "upgrades90d" in rec:
            counts["withRatings"] += 1
        if "estimates" in rec:
            counts["withEstimates"] += 1
        if "earningsDate" in rec:
            counts["withEarningsDate"] += 1
        if "errors" in rec:
            counts["withErrors"] += 1
        if qs is None:
            missing["summary"].append(sym)

    # --- News-Block: nur Meldungen mit Treffer in der Filterliste; ehrlich leer bei Fehler
    news_all = []
    for sym, rec in symbols.items():
        raw_news = newsmod.news_cache_read(cache_dir, sym)
        if raw_news is None:
            continue
        news_list, news_count = newsmod.build_news(raw_news, now)
        rec["newsCount"] = news_count
        if news_list:
            rec["news"] = news_list
            for n in news_list:
                news_all.append((sym, n["t"], n["titel"], newsmod.SEV_RANK.get(n["schwere"], 0)))
    if len(news_all) > newsmod.MAX_TOTAL_ITEMS:
        # Dateigröße deckeln: schwerste und neueste behalten
        news_all.sort(key=lambda x: (-x[3], -x[1]))
        keep = {(x[0], x[1], x[2]) for x in news_all[:newsmod.MAX_TOTAL_ITEMS]}
        for sym, rec in symbols.items():
            if "news" in rec:
                kept = [n for n in rec["news"] if (sym, n["t"], n["titel"]) in keep]
                if kept:
                    rec["news"] = kept
                else:
                    rec.pop("news", None)
        log(f"News gedeckelt: {len(news_all)} Meldungen -> {newsmod.MAX_TOTAL_ITEMS}")
    for sym, rec in symbols.items():
        if rec.get("news"):
            counts["withNews"] += 1
            if any(n.get("schwere") == "hoch" for n in rec["news"]):
                counts["withNewsHigh"] += 1

    meta = {
        "schema": SCHEMA_ID,
        "generatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generatedAtEpoch": now,
        "source": "Yahoo Finance (v8 chart, v10 quoteSummary; inoffiziell, verzögert); Stooq nur als Chart-Fallback",
        "universe": {"count": len(items), "retrieved": universe_meta.get("retrieved")},
        "format": {
            "key": "Symbol-Schlüssel = yahooSymbol aus universe.json",
            "t": "Tagesabstände: t[0]=0, t[i]=Tage seit dem vorherigen Balken; Tag i = fromDay + Summe(t[0..i]) (epochDay, Datum in Börsenzeitzone)",
            "price": "ganzzahlig in Cent der Währung 'currency': Kurs = Wert / 100",
            "v": "Stück in Tausend: Volumen = Wert * 1000; 0 = kein Volumen geliefert",
            "history": "Spaltenarrays, aufsteigend nach t, letzte n Handelstage",
        },
        "history": {"barsFull": bars_full, "barsCompact": bars_compact, "fullRule": full_rule},
        "counts": counts,
        "historyCheck": {
            "thresholds": {"flatMax": HISTORY_FLAT_MAX, "zeroVolumeMax": HISTORY_ZEROVOL_MAX,
                           "jumpMax": HISTORY_JUMP_MAX},
            "replaced": replaced_hist,
            "dropped": dropped_hist,
        },
        "symbols": symbols,
    }
    return meta, missing


def write_json(meta: dict, out_path: str) -> int:
    """Eine Zeile je Symbol (diff-freundlich, kompakt)."""
    head = {k: v for k, v in meta.items() if k != "symbols"}
    lines = ["{"]
    for k, v in head.items():
        lines.append(f' {json.dumps(k, ensure_ascii=False)}:{json.dumps(v, ensure_ascii=False, separators=(",", ":"))},')
    lines.append(' "symbols":{')
    syms = list(meta["symbols"].items())
    for i, (sym, rec) in enumerate(syms):
        comma = "," if i < len(syms) - 1 else ""
        lines.append(f'  {json.dumps(sym, ensure_ascii=False)}:{json.dumps(rec, ensure_ascii=False, separators=(",", ":"))}{comma}')
    lines.append(" }")
    lines.append("}")
    text = "\n".join(lines) + "\n"
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, out_path)
    return len(text.encode("utf-8"))


# --------------------------------------------------------------------------
# Hauptprogramm
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Roja-Terminal Marktdaten-Datei erzeugen")
    ap.add_argument("--universe", default=DEFAULT_UNIVERSE)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE)
    ap.add_argument("--cache-hours", type=float, default=0.0,
                    help="Rohdaten-Cache so viele Stunden wiederverwenden (Standard 0 = immer frisch abrufen; "
                         "z. B. 10 = Cache eines abgebrochenen Laufs als Reserve nutzen)")
    ap.add_argument("--no-fetch", action="store_true", help="nur aus Cache bauen, kein Netz")
    ap.add_argument("--no-news", action="store_true", help="News-Abruf überspringen (Test)")
    ap.add_argument("--news-workers", type=int, default=2, help="parallele News-Abrufe (Standard 2)")
    ap.add_argument("--no-summary", action="store_true", help="nur Kurse abrufen (Test)")
    ap.add_argument("--limit", type=int, default=None, help="nur die ersten N Symbole (Test)")
    ap.add_argument("--bars-full", type=int, default=250)
    ap.add_argument("--bars-compact", type=int, default=110)
    ap.add_argument("--full-rule", choices=["dax", "dax_multi", "all", "none"], default="dax_multi",
                    help="welche Symbole die volle Historie bekommen")
    args = ap.parse_args()

    with open(args.universe, "r", encoding="utf-8") as f:
        uni = json.load(f)
    items = uni["items"] if isinstance(uni, dict) else uni
    if args.limit:
        items = items[:args.limit]
    log(f"Universum: {len(items)} Symbole aus {os.path.basename(args.universe)}")

    fetch_stats = {}
    news_stats = {}
    if not args.no_fetch:
        t0 = time.time()
        news_res = {}
        news_thread = None
        if not args.no_news:
            def _news_job():
                try:
                    news_res.update(newsmod.fetch_news_all(
                        items, args.cache_dir, args.cache_hours, workers=args.news_workers,
                        pause=0.6, log=lambda *a, **k: None))
                except Exception as e:  # noqa: BLE001
                    news_res["fatal"] = f"{e.__class__.__name__}: {e}"
            news_thread = threading.Thread(target=_news_job, daemon=True)
            news_thread.start()
            log(f"News-Abruf gestartet (parallel, {args.news_workers} Threads, für {len(items)} Symbole)")
        fetch_stats = fetch_all(items, args.cache_dir, args.cache_hours, args.limit,
                                skip_summary=args.no_summary)
        if news_thread is not None:
            news_thread.join()
            news_stats = dict(news_res)
            log(f"News-Abruf fertig: neu {news_stats.get('fetched', 0)} · Cache {news_stats.get('cached', 0)} · "
                f"fehlgeschlagen {news_stats.get('failed', 0)} · Drosselereignisse {news_stats.get('throttle_events', 0)} · "
                f"{news_stats.get('elapsed', 0)/60:.1f} min" + (f" · FEHLER {news_stats['fatal']}" if news_stats.get("fatal") else ""))
            for nsym, nerr in (news_stats.get("errors") or {}).items():
                fetch_stats.setdefault("errors", {}).setdefault(nsym, {})["news"] = nerr
        log(f"Abruf fertig in {(time.time()-t0)/60:.1f} min · neu: chart {fetch_stats['chart']}, "
            f"summary {fetch_stats['summary']} · Stooq-Fallback {fetch_stats['chart_stooq']} · "
            f"Drosselereignisse {fetch_stats['throttle_events']}")

    meta, missing = build(items, args.cache_dir, args.bars_full, args.bars_compact,
                          args.full_rule, uni if isinstance(uni, dict) else {},
                          fetch_errors=fetch_stats.get("errors"))
    size = write_json(meta, args.out)
    c = meta["counts"]
    log(f"Geschrieben: {args.out} · {size/1024/1024:.2f} MB ({size} Bytes) · Stand {meta['generatedAt']}")
    log(f"Abdeckung: {c['symbols']} Symbole · Historie {c['withHistory']} · Kurs {c['withPrice']} · "
        f"Fundamentals {c['withFundamentals']} · KGV {c['withValuation']} · Dividende {c['withDividend']} · "
        f"Kursziel {c['withTarget']} · Ratings {c['withRatings']} · Schätzungen {c['withEstimates']} · "
        f"Quartalstermin {c['withEarningsDate']} · News {c['withNews']} (Schwere hoch {c['withNewsHigh']}) · "
        f"Historie ersetzt {c['withHistoryReplaced']} · Historie weggelassen {c['withHistoryDropped']} · "
        f"Intraday {c.get('withIntraday', 0)} · mit Fehlern {c['withErrors']}")
    hc = meta.get("historyCheck") or {}
    if hc.get("replaced"):
        log("Kursreihe unbrauchbar, Ersatzreihe verwendet: "
            + ", ".join(f"{k} -> {v}" for k, v in hc["replaced"].items()))
    if hc.get("dropped"):
        log("Kursreihe unbrauchbar, Historie weggelassen: "
            + ", ".join(f"{k} ({v})" for k, v in hc["dropped"].items()))
    if missing["chart"]:
        log(f"OHNE Historie ({len(missing['chart'])}): {', '.join(missing['chart'][:40])}")
    if missing["summary"]:
        log(f"OHNE Fundamentaldaten ({len(missing['summary'])}): {', '.join(missing['summary'][:40])}")
    with open(os.path.join(os.path.dirname(os.path.abspath(args.out)), "last_run.json"), "w", encoding="utf-8") as f:
        json.dump({"finishedAt": meta["generatedAt"], "sizeBytes": size, "counts": c,
                   "missingChart": missing["chart"], "missingSummary": missing["summary"],
                   "historyReplaced": hc.get("replaced") or {},
                   "historyDropped": hc.get("dropped") or {},
                   "fetch": {k: v for k, v in fetch_stats.items() if k != "errors"},
                   "news": {k: v for k, v in news_stats.items() if k != "errors"}},
                  f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
