# Roja-Terminal – externe Marktdaten

(c) by Roja 2026

Marktdaten-Datei für die Android-App **Roja-Terminal**:
Kurse/OHLC, Fundamentaldaten, Analysten-Kursziele, Analysten-Revisionen und
Quartalstermine für die 558 Symbole aus dem App-Universum (S&P 500,
Nasdaq-100, DAX). Die Datei wird **fünfmal täglich** neu erzeugt.

**Feste URL für die App (Branch `daten`):**

```
https://raw.githubusercontent.com/platinstaub-sudo/roja-terminal-daten/daten/marketdata.json
```

Die Datei **ergänzt** die normalen Abrufe der App (Yahoo, Alpha Vantage, FMP,
Finnhub), sie ersetzt sie nicht. Sie ist öffentlich lesbar, ohne Anmeldung
und ohne API-Key.

## Wann die Datei neu kommt

| Lauf (Berliner Zeit) | App-Aktualisierung |
|---|---|
| 07:15 | 07:30 |
| 08:15 | 08:30 |
| 13:00 | 13:15 |
| 15:35 | 15:50 |
| 23:00 | 23:15 |

Ein Lauf dauert etwa 9–10 Minuten; die Datei ist also vor der jeweiligen
App-Aktualisierung fertig. Der Zeitpunkt des letzten Stands steht in der
Datei selbst (`generatedAt`, ISO-UTC, und `generatedAtEpoch`).

## Was drin ist

| Block | Felder (Auszug) |
|---|---|
| Kurs / Handelsplatz | `currency`, `exchange`, `price`, `prevClose`, `open`, `dayHigh`, `dayLow`, `volume`, `marketTime`, `week52High`, `week52Low` |
| Kurshistorie | `history`: `t`, `o`, `h`, `l`, `c`, `v` als Spaltenarrays (250 Handelstage für alle 558 Symbole) |
| Fundamentaldaten | `marketCap`, `trailingPE`, `forwardPE`, `pegRatio`, `priceToBook`, `priceToSales`, `trailingEps`, `forwardEps`, `totalRevenue`, `ebitda`, `freeCashflow`, `revenueGrowth`, `earningsGrowth`, `profitMargins`, `operatingMargins`, `grossMargins`, `returnOnEquity`, `returnOnAssets`, `debtToEquity`, `beta`, `sharesOutstanding`, `floatShares`, `averageVolume` … |
| Dividende | `dividendYieldPct` (Prozent), `dividendRate`, `payoutRatio`, `exDividendDate`, `dividendDate` |
| Analysten | `targetPrice`, `targetMedian`, `targetHigh`, `targetLow`, `analystCount`, `recommendationKey`, `recommendationMean`, `strongBuy` … `strongSell` |
| Revisionen | `upgrades30d`, `downgrades30d`, `upgrades90d`, `downgrades90d`, `ratings[]` (letzte 5 Änderungen, 60 Tage), `estimates` (EPS-Schätzung, Wachstum, `epsTrend`, `revUp30`/`revDown30` … je Zeitraum `0q`, `+1q`, `0y`, `+1y`) |
| Quartalstermin | `earningsDate`, `earningsDateEnd`, `earningsDateIsEstimate` |

Vollständiges Schema mit Typen, Einheiten und Kotlin-Dekodierbeispiel:
[SCHEMA.md](SCHEMA.md).

Kurz zur Kodierung: `history.fromDay` ist der erste Tag als Tage seit
1970-01-01 (epochDay), `history.t` enthält die Tagesabstände (`t[0] = 0`),
`history.o/h/l/c` sind ganzzahlig in **Cent** (Kurs = Wert / 100), `history.v`
in **Tausend Stück**. Fehlende Felder bedeuten „keine Daten“ – es wird nichts
geschätzt oder aufgefüllt.

## Aufbau des Repositorys

| Branch | Inhalt | Ablage |
|---|---|---|
| `main` | `README.md`, `SCHEMA.md`, `tools/` | Doku und Skripte, per Contents-API |
| `daten` | **nur** `marketdata.json` | je Lauf ein einzelner Commit ohne Eltern, per Force-Push |

Der Branch `daten` enthält immer genau einen Stand (eine Datei, ein Commit).
Alte Stände bleiben nicht als Historie liegen; das Repository wächst dadurch
nicht mit jedem Lauf. Die App liest ausschließlich die raw-URL oben.

| Datei (Branch `main`) | Inhalt |
|---|---|
| `SCHEMA.md` | vollständige Feldbeschreibung |
| `tools/marketdata.py` | Generator: Abruf (Drosselung, Cache-Reserve) + Bau der Datei |
| `tools/upload.py` | Upload: Doku auf `main`, Datendatei als Orphan-Commit auf `daten` |
| `tools/validate.py` | Prüfung der Datei (Struktur, OHLC, Abdeckung) |
| `tools/run_daily.sh` | ein kompletter Lauf in einem Befehl |

## Wie die Datei entsteht

Quellen sind **kostenlos und ohne API-Key**: Yahoo Finance (v8 `chart` für
Tageskerzen, v10 `quoteSummary` für Fundamentaldaten, Analysten, Revisionen,
Quartalstermine) und – nur falls Yahoo gar keine Kerzen liefert – Stooq als
CSV-Fallback (Stooq liefert derzeit eine JavaScript-Prüfseite statt CSV; der
Fallback ist deshalb praktisch nicht nutzbar, im Lauf 12/2026: 0 Symbole).
Abgerufen wird gedrosselt (ca. 1,3 s je Symbol, rund 1.100 Anfragen je Lauf)
mit Wiederholung bei HTTP 429; ein Lauf über alle 558 Symbole dauert etwa
9–10 Minuten.

```
GITHUB_TOKEN="..." /workspace/roja-daten/run_daily.sh
```

Jeder Lauf holt **frisch** bei Yahoo ab (`--cache-hours 0`); der Stand des
Vorlaufs wird nicht wiederverwendet. Der Rohdaten-Cache wird trotzdem bei
jedem Abruf fortgeschrieben und dient als Abbruch-Reserve:
`run_daily.sh --resume` übernimmt Cache-Einträge bis 10 Stunden Alter und holt
ältere neu. Schlägt ein Abruf fehl, während ein älterer Cache-Eintrag
existiert, steht das im Symbol unter `errors` mit Cache-Zeitstempel
(„Abruf fehlgeschlagen; Daten aus Cache (Abruf …)“) – nichts wird als frisch
ausgegeben, was alt ist.

Der Lauf ist ohne Rückfragen lauffähig und idempotent: unveränderte Dateien
werden nicht erneut hochgeladen, ein zweiter Lauf zur selben Minute startet
nicht parallel (Lock-Datei), am Ende stehen Zeitstempel, Dateigröße und
Abdeckung; die vollständige Statistik landet in `last_run.json` (lokal, nicht
im Repo) und `run.log`.

## Abdeckung und Grenzen (Lauf vom 2026-12-29)

- **558 von 558 Symbolen** mit Kurshistorie, Kurs und Fundamentaldaten;
  0 Symbole mit Fehlereintrag. Dateigröße 5,58 MB.
- Kursziel: 554 von 558 (ohne ERIE, FOX, L, NWS). EPS-Schätzungen: 556,
  Quartalstermin: 557.
- Rating-Änderungen: 514 von 558 – bei US-Werten 503 von 518, bei DAX-Werten
  nur 1 von 40, weil Yahoo für `.DE`-Symbole meist keine Rating-Historie
  liefert. Kursziele, Konsens und EPS-Schätzungen liegen für die DAX-Werte
  vollständig vor.
- Historie: 250 Handelstage für alle 558 Symbole (seit 29.12.2026); damit
  reicht die Datei auch für SMA 200.
- Kurse sind **unbereinigt** (kein Split-/Dividenden-Adjustment) und wie bei
  Yahoo inoffiziell, also verzögert (meist 15–20 Minuten). Der 13:00-Lauf
  liegt nach der Vormittagssession in Xetra (vor US-Eröffnung), der 15:35-Lauf
  trifft den US-Handel intraday, der 23:00-Lauf die US-Schlusskurse, die
  Morgenläufe (07:15, 08:15) den Stand vor Xetra-Eröffnung.
- `dividendYieldPct: 0` heißt „zahlt keine Dividende“; ein fehlendes Feld
  heißt „Quelle liefert nichts“.
- Reine Datenbereitstellung, keine Anlageempfehlung. Fehler in der Quelle
  werden nicht geglättet.
