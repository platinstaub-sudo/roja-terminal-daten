# Roja-Terminal – externe Marktdaten

(c) by Roja 2026

Tagesaktuelle Marktdaten-Datei für die Android-App **Roja-Terminal**:
Kurse/OHLC, Fundamentaldaten, Analysten-Kursziele, Analysten-Revisionen und
Quartalstermine für die 558 Symbole aus dem App-Universum (S&P 500,
Nasdaq-100, DAX).

**Feste URL für die App:**

```
https://raw.githubusercontent.com/platinstaub-sudo/roja-terminal-daten/main/marketdata.json
```

Die Datei **ergänzt** die normalen Abrufe der App (Yahoo, Alpha Vantage, FMP,
Finnhub), sie ersetzt sie nicht. Sie ist öffentlich lesbar, ohne Anmeldung
und ohne API-Key.

## Was drin ist

| Block | Felder (Auszug) |
|---|---|
| Kurs / Handelsplatz | `currency`, `exchange`, `price`, `prevClose`, `open`, `dayHigh`, `dayLow`, `volume`, `marketTime`, `week52High`, `week52Low` |
| Kurshistorie | `history`: `t`, `o`, `h`, `l`, `c`, `v` als Spaltenarrays (250 Tage für DAX + Titel in zwei Indizes, sonst 110 Tage) |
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

## Dateien in diesem Repository

| Datei | Inhalt |
|---|---|
| `marketdata.json` | die Datendatei (eine Zeile je Symbol) |
| `SCHEMA.md` | vollständige Feldbeschreibung |
| `tools/marketdata.py` | Generator: Abruf (mit Cache/Drosselung) + Bau der Datei |
| `tools/upload.py` | Upload über die GitHub-Contents-API (idempotent) |
| `tools/validate.py` | Prüfung der Datei (Struktur, OHLC, Abdeckung) |
| `tools/run_daily.sh` | Tageslauf in einem Befehl |

## Wie die Datei entsteht

Quellen sind **kostenlos und ohne API-Key**: Yahoo Finance (v8 `chart` für
Tageskerzen, v10 `quoteSummary` für Fundamentaldaten, Analysten, Revisionen,
Quartalstermine) und – nur falls Yahoo gar keine Kerzen liefert – Stooq als
CSV-Fallback (Stooq liefert derzeit eine JavaScript-Prüfseite statt CSV; der
Fallback ist deshalb praktisch nicht nutzbar, im Lauf 12/2026: 0 Symbole). Abgerufen wird gedrosselt (ca. 1,3 s je Symbol), mit Cache
(10 h) und Wiederholung bei HTTP 429; ein Tageslauf über alle 558 Symbole
dauert etwa 10 Minuten und braucht rund 1.100 Anfragen.

```
GITHUB_TOKEN="..." /workspace/roja-daten/run_daily.sh
```

Der Lauf ist ohne Rückfragen lauffähig und idempotent: unveränderte Dateien
werden nicht erneut hochgeladen, ein Abbruch wird beim nächsten Start aus dem
Cache fortgesetzt. Am Ende steht eine Zeile mit Zeitstempel,
Dateigröße und Abdeckung; die vollständige Statistik landet in `last_run.json`
(lokal, nicht im Repo).

## Abdeckung und Grenzen (Lauf vom 2026-12-29)

- **558 von 558 Symbolen** mit Kurshistorie, Kurs und Fundamentaldaten;
  0 Symbole mit Fehlereintrag. Dateigröße 3,63 MB.
- Kursziel: 554 von 558 (ohne ERIE, FOX, L, NWS). EPS-Schätzungen: 556,
  Quartalstermin: 557.
- Rating-Änderungen: 514 von 558 – bei US-Werten 503 von 518, bei DAX-Werten
  nur 1 von 40, weil Yahoo für `.DE`-Symbole meist keine Rating-Historie
  liefert. Kursziele, Konsens und EPS-Schätzungen liegen für die DAX-Werte
  vollständig vor.
- Historie: 250 Handelstage für DAX-Werte und Titel in zwei Indizes (125),
  110 Handelstage für die übrigen (433); für SMA 200 bei den übrigen Titeln
  bleibt der normale Abruf der App nötig.
- Kurse sind **unbereinigt** (kein Split-/Dividenden-Adjustment) und wie bei
  Yahoo inoffiziell, also verzögert (meist 15–20 Minuten).
- `dividendYieldPct: 0` heißt „zahlt keine Dividende“; ein fehlendes Feld
  heißt „Quelle liefert nichts“.
- Reine Datenbereitstellung, keine Anlageempfehlung. Fehler in der Quelle
  werden nicht geglättet.
