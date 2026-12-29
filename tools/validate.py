#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Roja-Terminal – Prüfung der Marktdaten-Datei
(c) by Roja 2026

Prüft marketdata.json auf Struktur und Plausibilität (ohne Netz):
  * gültiges JSON, Schema-Kopf, Anzahl Symbole == universe.json
  * history: Arrays gleich lang, t-Abstände > 0, fromDay/toDay stimmen
  * letzter Schlusskurs nahe am Kursfeld
  * keine null-Werte, keine NaN/Infinity
  * Abdeckungsstatistik nach Markt (DAX/US) und Datenblock
  * Kursreihen-Prüfung: ersetzte Reihen (historyFrom) haben Historie, Herkunft
    in priceSource und historyCheck; weggelassene Reihen haben keine Historie,
    dafür errors.history und historyCheck

Aufruf: python3 validate.py [datei]
"""
from __future__ import annotations

import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "marketdata.json")
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    data = json.loads(text)
    uni = json.load(open(os.path.join(ROOT, "universe.json"), encoding="utf-8"))["items"]
    problems = []

    assert data["schema"].startswith("roja-terminal-marktdaten/")
    syms = data["symbols"]
    if len(syms) != len(uni):
        problems.append(f"Anzahl Symbole {len(syms)} != Universum {len(uni)}")
    for it in uni:
        if it["yahooSymbol"] not in syms:
            problems.append(f"fehlt: {it['yahooSymbol']}")

    if "null" in text or "NaN" in text or "Infinity" in text:
        problems.append("Text enthält null/NaN/Infinity")

    n_full = n_compact = 0
    bar_dev = []
    for key, r in syms.items():
        h = r.get("history")
        if not h:
            continue
        n = h["n"]
        if n >= 250:
            n_full += 1
        else:
            n_compact += 1
        lens = {k: len(h[k]) for k in ("t", "o", "h", "l", "c", "v")}
        if len(set(lens.values())) != 1 or list(lens.values())[0] != n:
            problems.append(f"{key}: history-Arrays ungleich lang {lens} n={n}")
            continue
        day = h["fromDay"]
        for i in range(n):
            if i > 0:
                if h["t"][i] <= 0 or h["t"][i] > 10:
                    problems.append(f"{key}: unplausibler Tagesabstand {h['t'][i]} an {i}")
                    break
                day += h["t"][i]
            if not (h["l"][i] <= h["o"][i] <= h["h"][i] and h["l"][i] <= h["c"][i] <= h["h"][i]):
                problems.append(f"{key}: OHLC inkonsistent an {i}")
                break
        if day != h["toDay"]:
            problems.append(f"{key}: toDay {h['toDay']} != Summe t {day}")
        price = r.get("price")
        if price:
            bar_dev.append(abs(h["c"][-1] / 100.0 - price) / price)

    # News-Block prüfen
    SEV = {"hoch", "mittel", "niedrig"}
    DIR = {"negativ", "positiv", "neutral"}
    n_news_syms = n_news_high = 0
    for key, r in syms.items():
        if "newsCount" in r and not isinstance(r["newsCount"], int):
            problems.append(f"{key}: newsCount kein Int")
        for n in r.get("news") or []:
            if not isinstance(n.get("t"), int):
                problems.append(f"{key}: news.t kein Int")
            if n.get("schwere") not in SEV:
                problems.append(f"{key}: news.schwere unzulässig {n.get('schwere')!r}")
            if n.get("richtung") not in DIR:
                problems.append(f"{key}: news.richtung unzulässig {n.get('richtung')!r}")
            for f in ("titel", "quelle", "url", "kategorie"):
                if f not in n or not isinstance(n[f], str):
                    problems.append(f"{key}: news.{f} fehlt")
        if r.get("news"):
            if len(r["news"]) > 5:
                problems.append(f"{key}: mehr als 5 news-Einträge")
            if len(r["news"]) > r.get("newsCount", 0):
                problems.append(f"{key}: news länger als newsCount")
            n_news_syms += 1
            if any(n.get("schwere") == "hoch" for n in r["news"]):
                n_news_high += 1
    print(f"News: {n_news_syms} Symbole mit Meldungen, davon {n_news_high} mit Schwere hoch")
    # Kursreihen-Prüfung / Ersatzlinien
    n_replaced = n_dropped = 0
    uni_by_sym = {it["yahooSymbol"]: it for it in uni}
    for key, r in syms.items():
        hc = r.get("historyCheck")
        it = uni_by_sym.get(key) or {}
        if hc:
            status = hc.get("status")
            if status == "replaced":
                n_replaced += 1
                alt = it.get("historyFrom")
                if not alt:
                    problems.append(f"{key}: ersetzte Reihe ohne historyFrom im Universum")
                elif hc.get("used") != alt or r.get("historyFrom") != alt:
                    problems.append(f"{key}: Ersatzreihe {alt} != historyCheck/historyFrom")
                if "history" not in r:
                    problems.append(f"{key}: ersetzte Reihe ohne history")
                if "Ersatzreihe" not in (r.get("priceSource") or ""):
                    problems.append(f"{key}: priceSource kennzeichnet Ersatzreihe nicht")
            elif status == "dropped":
                n_dropped += 1
                if "history" in r:
                    problems.append(f"{key}: unbrauchbare Reihe mit history geliefert")
                if not (r.get("errors") or {}).get("history"):
                    problems.append(f"{key}: weggelassene Historie ohne errors.history")
            else:
                problems.append(f"{key}: historyCheck.status unzulässig {status!r}")
        elif it.get("historyFrom") and "history" in r:
            # Ersatzlinie hinterlegt, Originalreihe aber brauchbar -> Ersatz nicht nötig
            if r.get("historyFrom"):
                problems.append(f"{key}: historyFrom gesetzt ohne historyCheck")
        if r.get("historyFrom") and it.get("historyFrom") and r["historyFrom"] != it["historyFrom"]:
            problems.append(f"{key}: historyFrom {r['historyFrom']} != Universum {it['historyFrom']}")
    counts = data.get("counts") or {}
    if counts.get("withHistoryReplaced", 0) != n_replaced:
        problems.append(f"counts.withHistoryReplaced {counts.get('withHistoryReplaced')} != {n_replaced}")
    if counts.get("withHistoryDropped", 0) != n_dropped:
        problems.append(f"counts.withHistoryDropped {counts.get('withHistoryDropped')} != {n_dropped}")
    print(f"Kursreihen: {n_replaced} ersetzt, {n_dropped} weggelassen")
    for key, r in syms.items():
        hc = r.get("historyCheck") or {}
        if hc:
            print(f"  {key}: {hc.get('status')}" + (f" -> {hc.get('used')}" if hc.get("used") else "")
                  + f" [{','.join(hc.get('rules') or [])}]")
    # Abdeckung nach Markt
    by_market = {}
    for it in uni:
        r = syms[it["yahooSymbol"]]
        m = it["market"]
        d = by_market.setdefault(m, {"n": 0, "hist": 0, "target": 0, "ratings": 0,
                                     "estimates": 0, "earningsDate": 0, "divYield": 0,
                                     "news": 0, "newsHigh": 0, "newsCount": 0})
        d["n"] += 1
        d["hist"] += 1 if "history" in r else 0
        d["target"] += 1 if "targetPrice" in r else 0
        d["ratings"] += 1 if "ratings" in r else 0
        d["estimates"] += 1 if "estimates" in r else 0
        d["earningsDate"] += 1 if "earningsDate" in r else 0
        d["divYield"] += 1 if "dividendYieldPct" in r else 0
        d["news"] += 1 if r.get("news") else 0
        d["newsHigh"] += 1 if any(n.get("schwere") == "hoch" for n in (r.get("news") or [])) else 0
        d["newsCount"] += r.get("newsCount", 0)

    print(f"Datei: {path}")
    print(f"Größe: {os.path.getsize(path)/1024/1024:.2f} MB · Stand: {data['generatedAt']} · "
          f"Symbole: {len(syms)} · Historie voll {n_full} / kompakt {n_compact}")
    print("Abdeckung je Markt:")
    for m, d in sorted(by_market.items()):
        print(f"  {m}: {d}")
    if bar_dev:
        print(f"Abweichung letzter Schlusskurs vs. price: Median {statistics.median(bar_dev)*100:.2f} %, "
              f"max {max(bar_dev)*100:.2f} %")
    print(f"Probleme: {len(problems)}")
    for p in problems[:30]:
        print("  -", p)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
