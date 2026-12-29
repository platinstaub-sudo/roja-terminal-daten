#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Roja-Terminal – News-Block: Schlagzeilen abrufen, auf Ernstes filtern
(c) by Roja 2026

Quellen (kostenlos, ohne Key, inoffiziell):
  * Yahoo-Finance-Suche  GET query1.finance.yahoo.com/v1/finance/search
        ?q=<symbol>&newsCount=10&quotesCount=0&enableFuzzyQuery=false
    liefert für US-Symbole Schlagzeilen mit Titel, Verlag, Link, Zeitpunkt.
  * Yahoo-News-RSS       feeds.finance.yahoo.com/rss/2.0/headline?s=<symbol>
        &region=DE&lang=de-DE
    als Fallback für .DE-Symbole (die Suche liefert dort keine News).
    Der RSS-Feed nennt keinen Verlag; "quelle" ist dann der Host der Meldung.

Ablauf je Symbol:
  1. Abruf (gedrosselt, bei HTTP 429 längerer Abstand, sonst ehrlich leer).
  2. Nur Schlagzeilen der letzten 48 Stunden, doppelte Titel entfernt.
  3. Jede Schlagzeile durch die Filterliste (deutsch + englisch): Kategorie,
     Schwere (hoch/mittel/niedrig), Richtung (negativ/positiv/neutral).
     Kein Treffer -> Meldung wird nicht aufgenommen (Datei bleibt klein).
  4. Höchstens 5 Meldungen je Symbol: zuerst nach Schwere, dann nach Zeit.
"""
from __future__ import annotations

import email.utils
import gzip
import json
import os
import random
import re
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, urlunsplit

import requests

LOOKBACK_H = 48
MAX_ITEMS = 5
# Obergrenze für alle Meldungen zusammen (Dateigröße): ~400 KB; darüber werden
# zuerst die niedrigsten Schweregrade und dann die ältesten Meldungen entfernt.
MAX_TOTAL_ITEMS = 1000
SEARCH_NEWS_COUNT = 10
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# --------------------------------------------------------------------------
# Filterliste: (kategorie, schwere, richtung, [Regexe])
# Reihenfolge = Priorität: die erste passende Regel gewinnt (die schwerste
# zuerst, damit z. B. "Kartellblockade" nicht als "Übernahme" zählt).
# Muster sind auf Titel (Schlagzeilen) ausgelegt, Groß/Klein egal.
# --------------------------------------------------------------------------
RULES: list[tuple[str, str, str, list[str]]] = [
    ("insolvenz", "hoch", "negativ", [
        r"\binsolvenz(en|antrag|verfahren)?\b", r"\binsolvent\b", r"\bpleite\b",
        r"\bbankrupt(cy)?\b", r"\bchapter\s*(11|7)\b", r"\bschutzschirmverfahren\b",
        r"\bgläubigerschutz\b", r"\bstark verschuldet\b",
        r"\bfiles? for (bankruptcy|insolvency)\b", r"\binsolvency (filing|proceedings)\b",
    ]),
    ("bilanzskandal", "hoch", "negativ", [
        r"\bbilanzskandal\b", r"\bbilanzfälschung\b", r"\bbuchhaltungsskandal\b",
        r"\bbetrug(sverdacht|sfall|sermittlung)?\b(?!s?prävention)", r"\bfraud(?![- ]?(prevention|protection|detection|fighting|awareness|defen[cs]e|prevent))\b", r"\baccounting (scandal|fraud|irregularities|errors)\b",
        r"\brestatement\b", r"\bbilanzkorrektur\b", r"\bunregelmäßigkeiten\b",
        r"\buntreue\b", r"\bembezzlement\b", r"\bcorporate scandal\b",
    ]),
    ("gewinnwarnung", "hoch", "negativ", [
        r"\bgewinnwarnung\b", r"\bgewinnwarnungen\b", r"\bprofit warning\b", r"\bearnings warning\b",
        r"\bwarns? (on|about|of) (profit|earnings|results)\b", r"\bwarns? of (lower|weaker|disappointing)\b",
        r"\bprofit alert\b", r"\bearnings alert\b", r"\bprofit shortfall\b", r"\bgewinnalarm\b",
    ]),
    ("verlustwarnung", "hoch", "negativ", [
        r"\bverlustwarnung\b", r"\bloss warning\b", r"\bwarns? of (a )?loss(es)?\b",
        r"\bexpects? (a |an |to report a )?(net )?loss(es)?\b", r"\bto report (a )?(net )?loss(es)?\b",
        r"\bverlust (erwartet|prognostiziert|angekündigt)\b", r"\bverlustanzeige\b", r"\brote zahlen\b",
        r"\bslips? (in)?to (a )?loss\b", r"\bswings? to (a )?loss\b",
    ]),
    ("ausblick-zurueckgezogen", "hoch", "negativ", [
        r"\bausblick\b.{0,25}\b(zurückgezogen|gestrichen|aufgehoben|eingestellt)\b",
        r"\bprognose\b.{0,25}\b(zurückgezogen|gestrichen|aufgehoben)\b",
        r"\b(withdraws?|pulls?|retracts?|suspends?|scraps?)\b.{0,25}\b(outlook|guidance|forecast|targets?)\b",
        r"\b(outlook|guidance|forecast)\b.{0,20}\b(withdrawn|retracted|suspended|scrapped)\b",
        r"\bno longer (stands by|reaffirms?|issues?) (its )?(outlook|guidance|forecast)\b",
        r"\bzieht\b.{0,30}\b(ausblick|prognose|jahresausblick|jahresprognose|ziele?)\b.{0,20}\bzurück\b",
        r"\b(ausblick|prognose|ziele?)\b.{0,20}\bzieht\b.{0,15}\bzurück\b",
    ]),
    ("dividendenkuerzung", "hoch", "negativ", [
        r"\bdividendenkürzung\b", r"\bdividende\b.{0,25}\b(gekürzt|gestrichen|ausgesetzt|gesenkt|halbiert)\b",
        r"\b(cuts?|slashes?|reduces?|lowers?|halves?|suspends?|scraps?)\b.{0,20}\bdividend\b",
        r"\bdividend\b.{0,20}\b(cut|suspended|slashed|reduced|lowered|scrapped)\b",
        r"\bsuspends? (its )?(quarterly |annual )?dividend\b",
    ]),
    ("prognose-gesenkt", "hoch", "negativ", [
        r"\bprognose\b.{0,25}\b(gesenkt|reduziert|heruntergesetzt|gekürzt)\b",
        r"\bausblick\b.{0,25}\b(gesenkt|reduziert|heruntergesetzt|getrübt)\b",
        r"\b(cuts?|lowers?|reduces?|slashes?|trims?)\b.{0,30}\b(outlook|guidance|forecast|projection|estimates?)\b",
        r"\b(outlook|guidance|forecast|projection)\b.{0,20}\b(cut|lowered|reduced|slashed|trimmed|weakened)\b",
        r"\bdownbeat (outlook|forecast|guidance)\b", r"\bweak(er)? (outlook|guidance|forecast)\b",
        r"\b(gesenkte|reduzierte|schwächere) (prognose|erwartungen|ausblick)\b",
        r"\btrübt (den )?ausblick\b", r"\bdämpft (die )?prognose\b",
        r"\bsenkt\b.{0,25}\b(prognose|jahresprognose|umsatzprognose|gewinnprognose|ausblick|jahresausblick|ziele|erwartungen)\b",
        r"\b(prognose|ausblick|ziele)\b.{0,20}\bsenkt\b",
        r"\bstuft\b.{0,30}\b(prognose|ausblick)\b.{0,20}\b(herunter|herab|zurück)\b",
    ]),
    ("umsatz-einbruch", "hoch", "negativ", [
        r"\bumsatz(einbruch|rückgang|sturz|bricht ein|brechen ein|sinkt|fällt)\b",
        r"\bumsatz\b.{0,25}\b(bricht ein|sinkt|fällt|stürzt|verfehlt|enttäuscht)\b",
        r"\b(revenue|sales)\b.{0,25}\b(plunge[sd]?|plummet(s|ed)?|slump(s|ed)?|tumble[sd]?|collapse[sd]?|drop(s|ped)?|fall(s|ing)?|decline[sd]?|miss(es|ed)?)\b",
        r"\b(misses?|missed)\b.{0,20}\brevenue\b", r"\brevenue miss\b", r"\bumsatz verfehlt\b",
        r"\bumsatz\b.{0,25}\bverfehl\w*\b",
    ]),
    ("gewinn-einbruch", "hoch", "negativ", [
        r"\bgewinn(einbruch|rückgang|sturz|stürzt|bricht ein|brechen ein|sinkt|fällt|schmilzt)\b",
        r"\bgewinn\b.{0,25}\b(bricht ein|bricht weg|sinkt|fällt|stürzt|verfehlt|enttäuscht)\b",
        r"\bprofits?\b.{0,25}\b(plunge[sd]?|plummet(s|ed)?|slump(s|ed)?|tumble[sd]?|collapse[sd]?|nosedive[sd]?|fall(s|ing)? sharply|drop(s|ped)? sharply)\b",
        r"\bearnings\b.{0,25}\b(plunge|plummet|slump|tumble|collapse|miss|misses|missed|shortfall)\b",
        r"\b(misses?|missed)\b.{0,20}\b(earnings|profit|eps)\b", r"\bearnings miss\b", r"\beps miss\b",
        r"\b(gewinn|ergebnis)\b.{0,20}\bverfehlt\b", r"\bverfehlt\b.{0,20}\b(gewinn|ergebnis|erwartungen)\b",
        r"\b(zahlen|quartalszahlen|ergebnis(se)?|gewinn|eps)\b.{0,25}\bverfehl(en|t|te|ten)\b",
        r"\bverfehlt\w*\b.{0,20}\b(ergebnis|gewinn|quartals|jahres|zahlen)\w*\b",
    ]),
    ("chef-abgang", "hoch", "negativ", [
        r"\b(ceo|cfo|finanzchef|finanzvorstand|vorstandschef|vorstandsvorsitzende[rn]?|geschäftsführer(in)?)\b.{0,45}\b(resign(s|ed|ing)?|steps? (down|aside)|exits?|quits?|to (leave|exit|step down)|departs?|tritt (zurück|ab)|geht|verlässt|wirft hin|hört auf|scheidet aus)\b",
        r"\b(rücktritt|abgang|ausstieg|absprung|abtritt)\b.{0,30}\b(ceo|cfo|vorstandschef|finanzvorstand|finanzchef|geschäftsführer)\b",
        r"\b(ceo|cfo)\b.{0,20}\b(resignation|exit|departure|steps down|stepping down|out)\b",
        r"\b(resigns?|steps? down|exits?|to exit|to leave)\b.{0,25}\b(as )?(ceo|cfo|chief executive|chief financial)\b",
        r"\b(ceo|cfo) (shuffle|shake-?up|vacancy)\b",
        r"\b(vorstandschef|vorstandsvorsitzende[rn]?|finanzvorstand|finanzchef|ceo|cfo|chef|chefin|vorstandsmitglied(er)?|topmanager)\b.{0,45}\b(tritt zurück|tritt ab|treten zurück|treten ab|rückt ab|geht|verlässt|wirft hin|hört auf|scheidet aus)\b",
        r"\baufhebungsvereinbarung\b",
        r"\b(rücktritt|abgang|ausstieg|absprung)\b.{0,20}\b(des|der|von)\b.{0,20}\b(chef|chefin|vorstand|ceo|cfo)\b",
    ]),
    ("rueckruf", "mittel", "negativ", [
        r"\brückruf(s)?\b", r"\brückrufaktion\b", r"\bproduktionsstopp\b", r"\bproduktionsstillstand\b",
        r"\bproduktion\b.{0,25}\b(gestoppt|unterbrochen|ausgesetzt|eingestellt)\b",
        r"\b(werk|fabrik)\b.{0,25}\b(geschlossen|stillgelegt|steht still)\b",
        r"\brecall(s|ed)?\b", r"\bproduction\b.{0,20}\b(halt(ed)?|stop(ped)?|suspension|shutdown|cut)\b",
        r"\b(halts?|suspends?|stops?)\b.{0,20}\bproduction\b", r"\bplant (shutdown|closure)\b",
        r"\bruft\b.{0,40}\bzurück\b", r"\bzurückgerufen\b",
    ]),
    ("kapitalerhoehung", "mittel", "negativ", [
        r"\bkapitalerhöhung\b", r"\bkapitalmaßnahme\b", r"\bverwässerung\b", r"\bverwässert\b",
        r"\baktienausgabe\b", r"\bbezugsrechts?ausgabe\b", r"\bplatzierung\b.{0,20}\baktien\b",
        r"\bcapital (increase|raise|raising)\b", r"\b(share|stock) (offering|sale|placement|issue)\b",
        r"\bsecondary offering\b", r"\bdilut(ion|ive)\b", r"\bsells? (new )?shares\b",
        r"\bplaces? (new )?shares\b", r"\bissues? new shares\b", r"\bconvertible (bond|note)s? offering\b",
    ]),
    ("kartellblockade", "mittel", "negativ", [
        r"\bkartell(amt|behörde|recht)?\b.{0,35}\b(blockiert|untersagt|verbietet|ablehnung|bedenken|prüft|prüfung)\b",
        r"\bwettbewerbshüter\b", r"\bantitrust\b.{0,30}\b(block|blocks|blocked|challenge|oppose|opposes|sue|sues|review|probe|concern|concerns|objection)\b",
        r"\b(blocks?|blocked|opposes?|challenges?|scraps?|halts?)\b.{0,30}\b(merger|takeover|acquisition|deal|bid)\b",
        r"\b(merger|takeover|acquisition|deal|bid)\b.{0,25}\b(blocked|scrapped|halted|opposed|challenged)\b",
        r"\bregulator(s|y)?\b.{0,20}\bblocks?\b", r"\bfusion\b.{0,25}\b(geblockt|blockiert|untersagt|geplatzt)\b",
        r"\bkartellrechtliche\b", r"\bübernahme\b.{0,25}\b(geplatzt|blockiert|untersagt)\b",
    ]),
    ("klage", "mittel", "negativ", [
        r"\bsammelklage\b", r"\bklage(s|welle)?\b", r"\bklagt\b", r"\bverklagt\b", r"\bkläger\b",
        r"\bermittlung(en)?\b", r"\bermittelt\b", r"\buntersuchung(en)?\b", r"\buntersucht\b",
        r"\brazzia\b", r"\bdurchsuchung\b", r"\bstaatsanwaltschaft\b", r"\bbeschlagnahmt\b",
        r"\blawsuit(s)?\b", r"\bsues?|sued\b", r"\bclass action\b", r"\binvestigation(s)?\b",
        r"\b(sec|doj|ftc|eu|federal|criminal|regulatory|antitrust|fraud|tax)\b.{0,15}\bprobe\b",
        r"\bprobe into\b", r"\binquiry\b", r"\bsubpoena(s|ed)?\b", r"\bindict(ed|ment)?\b",
        r"\bcharges? against\b", r"\bcriminal charges\b", r"\bsettles? (a )?(lawsuit|probe|investigation)\b",
    ]),
    ("herabstufung", "mittel", "negativ", [
        r"\bherabstufung\b", r"\bherabgestuft\b", r"\babgestuft\b", r"\bruntergestuft\b", r"\bheruntergestuft\b",
        r"\bdowngrade(s|d)?\b", r"\bdowngrading\b",
        r"\b(cuts?|lowers?|reduces?)\b.{0,20}\b(rating|stock|shares)\b.{0,15}\bto\b",
        r"\b(rating|recommendation)\b.{0,20}\b(cut|lowered|reduced)\b",
        r"\bcut to (sell|underperform|underweight|hold|neutral)\b",
        r"\banalyst(s)?\b.{0,25}\b(cut|downgrade|bearish)\b", r"\bbearish (call|note)\b",
        r"\bstuft?\b.{0,45}\bherab\b", r"\bstufen?\b.{0,45}\b(herab|herunter|zurück)\b",
        r"\bsenk(t|en)\b.{0,45}\bauf\s*['\"„“”]?(sell|underweight|underperform|reduce|hold|neutral|market perform|equal weight)\b",
        r"\brät\b.{0,15}\b(zum|zur)\b.{0,10}\b(verkauf|abstufung)\b", r"\bverkaufsempfehlung\b", r"\babstufung\b",
    ]),
    ("uebernahme", "mittel", "positiv", [
        r"\bübernahme(angebot|angebots|gerüchte|gespräche)?\b", r"\bübernimmt\b", r"\bmehrheitsübernahme\b",
        r"\bfusion(sgespräche|spläne)?\b", r"\b(merge|merger|merges)\b", r"\bacquisition\b", r"\bacquires?\b",
        r"\btakeover\b", r"\bbuyout\b", r"\btender offer\b", r"\btakeover bid\b",
        r"\bto acquire\b", r"\bkauft\b.{0,30}\b(übernimmt|mehrheit|anteile|zu)\b", r"\bübernahmeangebot\b",
        r"\bübernehmen\b", r"\bkauft\b.{0,60}\b(für|mehrheit|anteile|beteiligung)\b",
    ]),
    ("fuehrungswechsel", "niedrig", "neutral", [
        r"\bführungswechsel\b", r"\bpersonalie\b",
        r"\bneue[nmr]? (ceo|cfo|vorstandschef|vorstandsvorsitzende[rn]?|finanzvorstand|finanzchef|geschäftsführer(in)?)\b",
        r"\b(ernennt|bestellt|beruft)\b.{0,35}\b(ceo|cfo|vorstandschef|finanzvorstand|finanzchef|geschäftsführer)\b",
        r"\bappoints?\b.{0,35}\b(ceo|cfo|chief (executive|financial) officer)\b",
        r"\bnames? (a )?new (ceo|cfo)\b", r"\bnew (ceo|cfo)\b", r"\b(ceo|cfo)\b.{0,20}\b(appointed|named|tapped)\b",
    ]),
    ("vorsichtiger-ausblick", "mittel", "negativ", [
        r"\bpre-?close-?call\b", r"\bvorsichtiger (ausblick|ton|prognose|kommentar|pre-close)\b",
        r"\bklingen\b.{0,30}\bvorsichtig\b", r"\b(äußert|aeussert|zeigte|wirkt|gilt|klingt)\b.{0,25}\bvorsichtig",
        r"\b(überraschend|ueberraschend) vorsichtig\b", r"\bcautious (pre-close|tone|outlook|comment)\b",
        r"\btones? down\b", r"\bwarns? of (higher|rising) (costs?|energy costs?)\b",
        r"\bschwächeres? (geschäft|quartal|volumen)\b", r"\benttäuschende[n]? volumina\b",
        r"\bweaker[- ]than[- ]expected (volumes?|quarter|demand)\b",
    ]),
    ("kursziel-gesenkt", "niedrig", "negativ", [
        r"\bkursziel\b.{0,30}\b(gesenkt|reduziert|gekürzt|heruntergesetzt|nach unten)\b",
        r"\b(price target|target price|pt)\b.{0,30}\b(cut|cuts|lowered|reduced|slashed|trimmed|lowered to|cut to)\b",
        r"\b(cuts?|lowers?|reduces?|slashes?|trims?)\b.{0,20}\b(price target|target price)\b",
        r"\bsenk(t|en|te|ten)\b.{0,25}\bkursziel\b", r"\bkursziel\b.{0,20}\b(gekappt|gesenkt)\b",
        r"\bziel\b.{0,12}\b(runter|runtergesetzt|gesenkt|gekürzt)\b",
    ]),
]

_COMPILED = [(cat, sev, direction, [re.compile(p, re.IGNORECASE) for p in pats])
             for cat, sev, direction, pats in RULES]
SEV_RANK = {"hoch": 3, "mittel": 2, "niedrig": 1}


def classify_title(title: str):
    """Erste passende Regel gewinnt -> (kategorie, schwere, richtung) oder None."""
    if not title:
        return None
    for cat, sev, direction, regs in _COMPILED:
        for rx in regs:
            if rx.search(title):
                return cat, sev, direction
    return None


# --------------------------------------------------------------------------
# Aufbereitung
# --------------------------------------------------------------------------

def _clean_url(url: str) -> str:
    try:
        u = urlsplit(url.strip())
        if u.scheme not in ("http", "https"):
            return ""
        return urlunsplit((u.scheme, u.netloc, u.path, "", ""))
    except Exception:  # noqa: BLE001
        return ""


def _clean_source(name: str, url: str) -> str:
    if name:
        return name.strip()[:40]
    try:
        host = urlsplit(url).netloc.lower()
    except Exception:  # noqa: BLE001
        return ""
    host = host[4:] if host.startswith("www.") else host
    if host.endswith("finance.yahoo.com"):
        return "Yahoo Finance"
    return host[:40]


def _norm_title(t: str) -> str:
    return re.sub(r"[^0-9a-zäöüß]+", " ", (t or "").lower()).strip()


def build_news(raw_items: list[dict], now: int) -> tuple[list[dict], int]:
    """Aus den Roh-Schlagzeilen (Titel, quelle, url, t) den News-Block bauen.

    Rückgabe: (news, newsCount)
      news      = max. MAX_ITEMS relevante Meldungen (Filterliste), neueste zuerst
      newsCount = Anzahl aller Schlagzeilen der letzten LOOKBACK_H Stunden
                  (vor dem Ernst-Filter, Dubletten entfernt)
    """
    cutoff = now - LOOKBACK_H * 3600
    seen_title: set[str] = set()
    seen_url: set[str] = set()
    fresh: list[dict] = []
    for it in raw_items or []:
        try:
            t = int(it.get("t") or 0)
        except (TypeError, ValueError):
            continue
        if t < cutoff or t > now + 3600:
            continue
        title = (it.get("titel") or "").strip()
        if len(title) < 12:
            continue
        url = _clean_url(it.get("url") or "")
        nt = _norm_title(title)
        if nt in seen_title or (url and url in seen_url):
            continue
        seen_title.add(nt)
        if url:
            seen_url.add(url)
        fresh.append({"t": t, "titel": title[:200], "quelle": _clean_source(it.get("quelle") or "", url),
                      "url": url})
    news_count = len(fresh)
    hits = []
    for it in fresh:
        c = classify_title(it["titel"])
        if not c:
            continue
        cat, sev, direction = c
        rec = {"t": it["t"], "titel": it["titel"], "quelle": it["quelle"], "url": it["url"],
               "kategorie": cat, "schwere": sev, "richtung": direction}
        hits.append(rec)
    hits.sort(key=lambda r: (-SEV_RANK.get(r["schwere"], 0), -r["t"]))
    kept = hits[:MAX_ITEMS]
    kept.sort(key=lambda r: -r["t"])
    return kept, news_count


# --------------------------------------------------------------------------
# Abruf
# --------------------------------------------------------------------------

class Pacer:
    """Mindestpause zwischen Anfragen; bei 429 automatisch länger."""

    def __init__(self, base: float):
        self.interval = base
        self.base = base
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            if self.next_at > now:
                time.sleep(self.next_at - now)
            self.next_at = time.monotonic() + self.interval

    def ok(self) -> None:
        with self.lock:
            self.interval = max(self.base, self.interval * 0.95)

    def throttled(self) -> None:
        with self.lock:
            self.interval = min(6.0, self.interval * 1.6 + 0.2)


class NewsClient:
    def __init__(self, pause: float = 0.45):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept": "application/json, text/xml, */*"})
        self.pacer = Pacer(pause)
        self.throttle_events = 0

    def _get(self, url: str, params: dict | None = None, tries: int = 3):
        last = ""
        for attempt in range(tries):
            self.pacer.wait()
            try:
                r = self.s.get(url, params=params, timeout=20)
            except requests.RequestException as e:
                last = f"Netzwerkfehler: {e.__class__.__name__}"
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 200:
                self.pacer.ok()
                return r
            if r.status_code in (429, 999):
                self.throttle_events += 1
                self.pacer.throttled()
                wait = min(30, 3 * (attempt + 1)) + self.pacer.interval
                time.sleep(wait)
                last = f"HTTP {r.status_code} (Drosselung)"
                continue
            last = f"HTTP {r.status_code}"
            if r.status_code in (500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            break
        return last

    def search(self, sym: str):
        """Yahoo-Suche: -> (items, err)"""
        r = self._get("https://query1.finance.yahoo.com/v1/finance/search",
                      {"q": sym, "newsCount": SEARCH_NEWS_COUNT, "quotesCount": 0, "enableFuzzyQuery": "false"})
        if isinstance(r, str):
            return None, r
        try:
            j = r.json()
        except ValueError:
            return None, "Antwort kein JSON"
        items = []
        for n in j.get("news") or []:
            t = n.get("providerPublishTime")
            if t is None and n.get("pubDate"):
                try:
                    t = int(email.utils.parsedate_to_datetime(n["pubDate"]).timestamp())
                except Exception:  # noqa: BLE001
                    t = None
            items.append({"t": t, "titel": n.get("title") or "", "quelle": n.get("publisher") or "",
                          "url": n.get("link") or ""})
        return items, None

    def rss(self, sym: str, region: str = "DE", lang: str = "de-DE"):
        """Yahoo-News-RSS je Symbol: -> (items, err)"""
        r = self._get("https://feeds.finance.yahoo.com/rss/2.0/headline",
                      {"s": sym, "region": region, "lang": lang})
        if isinstance(r, str):
            return None, r
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            return None, "RSS nicht lesbar"
        items = []
        for it in root.findall("./channel/item"):
            pub = it.findtext("pubDate") or ""
            try:
                t = int(email.utils.parsedate_to_datetime(pub).timestamp())
            except Exception:  # noqa: BLE001
                t = None
            items.append({"t": t, "titel": (it.findtext("title") or "").strip(), "quelle": "",
                          "url": (it.findtext("link") or "").strip()})
        return items, None

    def news_for(self, sym: str):
        """Suche, ohne Treffer RSS-Fallback (DE: de-DE, sonst en-US). -> (items, err)"""
        items, err = self.search(sym)
        if items is None:
            return None, err
        if not items:
            if sym.endswith(".DE"):
                ritems, rerr = self.rss(sym, "DE", "de-DE")
            else:
                ritems, rerr = self.rss(sym, "US", "en-US")
            if ritems is not None:
                return ritems, None
            return [], rerr
        return items, None


def news_cache_path(cache_dir: str, sym: str) -> str:
    return os.path.join(cache_dir, "news", sym.replace("/", "_") + ".json.gz")


def news_cache_read(cache_dir: str, sym: str):
    """Roh-Schlagzeilen aus dem News-Cache (None = kein Cache-Eintrag)."""
    p = news_cache_path(cache_dir, sym)
    if not os.path.exists(p):
        return None
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            obj = json.load(f)
        items = obj.get("items")
        return items if isinstance(items, list) else None
    except Exception:  # noqa: BLE001
        return None


def news_cache_write(cache_dir: str, sym: str, items: list[dict]) -> None:
    p = news_cache_path(cache_dir, sym)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump({"fetchedAt": int(time.time()), "items": items}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


def fetch_news_all(items: list[dict], cache_dir: str, cache_hours: float,
                   workers: int = 2, pause: float = 0.45, log=print) -> dict:
    """News für alle Symbole holen (Threads, gedrosselt, Cache).

    Rückgabe: {"fetched": n, "cached": n, "failed": n, "throttle_events": n,
               "errors": {sym: "..."}, "elapsed": s}
    """
    todo = [it["yahooSymbol"] for it in items]
    stats = {"fetched": 0, "cached": 0, "failed": 0, "throttle_events": 0, "errors": {}}
    lock = threading.Lock()
    t0 = time.time()
    queue = list(todo)
    qlock = threading.Lock()

    def worker():
        client = NewsClient(pause)
        while True:
            with qlock:
                if not queue:
                    break
                sym = queue.pop(0)
            # Cache
            if cache_hours is None or cache_hours > 0:
                p = news_cache_path(cache_dir, sym)
                body = None
                if os.path.exists(p):
                    age_h = (time.time() - os.path.getmtime(p)) / 3600.0
                    if cache_hours is None or age_h <= cache_hours:
                        body = news_cache_read(cache_dir, sym)
                if body is not None:
                    with lock:
                        stats["cached"] += 1
                    continue
            items_new, err = client.news_for(sym)
            with lock:
                if items_new is None:
                    stats["failed"] += 1
                    old = os.path.exists(news_cache_path(cache_dir, sym))
                    stats["errors"][sym] = (err or "kein Ergebnis") + (
                        "; Daten aus Cache (Abruf " + time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(
                            os.path.getmtime(news_cache_path(cache_dir, sym)))) + ")" if old else "")
                else:
                    news_cache_write(cache_dir, sym, items_new)
                    stats["fetched"] += 1
        with lock:
            stats["throttle_events"] += client.throttle_events

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, workers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stats["elapsed"] = time.time() - t0
    return stats


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 2 and sys.argv[1] == "test":
        for line in sys.argv[2:]:
            print(f"{line[:70]:70} -> {classify_title(line)}")
    else:
        print(__doc__)
