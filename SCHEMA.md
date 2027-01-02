# Marktdaten-Datei – Schema (`roja-terminal-marktdaten/1`)

Externe Ergänzung für **Roja-Terminal**: eine JSON-Datei mit Kursdaten,
Fundamentaldaten, Analysten-Kurszielen, Analysten-Revisionen und
Quartalsterminen für alle Symbole aus `universe.json` (S&P 500, Nasdaq-100,
DAX, MDAX, SDAX, TecDAX und die als `Depot` markierten Titel). Die Datei
ergänzt die normalen Abrufe der App (Yahoo, Alpha Vantage,
FMP, Finnhub) – sie ersetzt sie nicht und ist kein Ersatz für eine
Live-Verbindung.

- URL: `https://raw.githubusercontent.com/platinstaub-sudo/roja-terminal-daten/daten/marketdata.bin`
  (Branch `daten`, öffentlich abrufbar, ohne Anmeldung; Doku und Skripte liegen
  auf `main`). Die Datei ist **AES-256-GCM-verschlüsselt**; das hier
  beschriebene JSON ist der Klartext darin. Format unten unter
  „Verschlüsselung (`marketdata.bin`)“.
- Neu erzeugt **fünfmal täglich**, Läufe 07:15, 08:15, 13:00, 15:35 und 23:00
  Berliner Zeit; die App aktualisiert jeweils 15 Minuten später (07:30, 08:30,
  13:15, 15:50, 23:15). Den Stand nennt `generatedAt`.
- Quelle: Yahoo Finance (v8 `chart`, v10 `quoteSummary`, inoffiziell und
  verzögert); Stooq nur als Chart-Fallback, wenn Yahoo keine Tageskerzen liefert.
  News-Block: Yahoo-Finance-Suche (`v1/finance/search`, `newsCount=10`) und –
  wenn die Suche nichts liefert – Yahoos News-RSS je Symbol (deutsch für
  `.DE`-Werte, englisch für US-Werte).
- Einheiten: Beträge in der jeweiligen Währung, Anteile als Dezimalbruch
  (0,094 = 9,4 %); nur Felder mit `Pct` sind Prozent.
- **Fehlende Felder = keine Daten.** Es wird nichts geschätzt oder aufgefüllt.
  Fehlt ein Feld, liefert die Quelle es für dieses Symbol nicht. Konnte ein
  ganzer Datenblock in diesem Lauf nicht geladen werden, steht das in `errors`.

## Verschlüsselung (`marketdata.bin`)

Byte-Layout der Datei auf Branch `daten` (Big-Endian-frei, reine Bytefolge):

| Bytes | Länge | Inhalt |
|---|---|---|
| 0–4 | 5 | Magic `ROJA1` (ASCII: `52 4F 4A 41 31`) |
| 5–16 | 12 | Nonce (je Lauf zufällig, `os.urandom(12)`) |
| 17 … n−17 | Klartextlänge | Ciphertext: AES-256-GCM über das JSON (UTF-8), kein Base64, kein Padding |
| n−16 … n−1 | 16 | GCM-Tag (Standard-GCM, am Ciphertext) |

- AAD = Magic `ROJA1` (5 Bytes) – muss beim Entschlüsseln genauso gesetzt werden.
- n = Klartextlänge + 33 Bytes (5 + 12 + 16).
- Schlüssel: 32 Bytes (256 Bit), Hex in `secret/marketdata.key` (lokal,
  Verzeichnis 700 / Datei 600, per `MARKTDATA_KEY_FILE` überschreibbar). Der
  Schlüssel liegt nicht im Repository, nicht in Logs, nicht in den Skripten.
- Kotlin (Android), Beispiel:

```kotlin
val blob = bytes                      // marketdata.bin
require(blob.size > 33 && String(blob, 0, 5, Charsets.US_ASCII) == "ROJA1")
val nonce = blob.copyOfRange(5, 17)
val ct = blob.copyOfRange(17, blob.size)
val cipher = Cipher.getInstance("AES/GCM/NoPadding")
cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key32, "AES"), GCMParameterSpec(128, nonce))
cipher.updateAAD("ROJA1".toByteArray(Charsets.US_ASCII))
val json = String(cipher.doFinal(ct), Charsets.UTF_8)   // wirft bei falschem Schlüssel
```

- Falscher Schlüssel oder veränderte Bytes → `AEADBadTagException`
  (`BadPaddingException`); es kommt kein Teil-Klartext heraus.
- Prüfen auf dem Rechner: `python3 tools/encrypt.py decrypt marketdata.bin out.json`
  bzw. `python3 tools/encrypt.py encrypt marketdata.json marketdata.bin`.

## Aufbau der Datei

```
{
  "schema": "roja-terminal-marktdaten/1",
  "generatedAt": "2026-12-29T22:00:39Z",     // ISO-8601, UTC
  "generatedAtEpoch": 1798581630,            // Unix-Sekunden
  "source": "Yahoo Finance (v8 chart, v10 quoteSummary; inoffiziell, verzögert); Stooq nur als Chart-Fallback",
  "universe": { "count": 678, "retrieved": "2026-12-29" },
  "format": { ... },                         // Kurzbeschreibung der Kodierung
  "history": { "barsFull": 250, "barsCompact": 110, "fullRule": "all" },
  "counts": { "symbols": 678, "withHistory": 677, ..., "withHistoryReplaced": 1, "withHistoryDropped": 1, "withIntraday": 0, ... },
  "historyCheck": { "thresholds": { ... }, "replaced": { "BBZA.DE": "BION.SW" }, "dropped": { "ADV.DE": "51 % identische Schlusskurse (…)" } },
  "symbols": {
    "ADS.DE": { ... },                       // Schlüssel = yahooSymbol
    "AAPL": { ... }
  }
}
```

- **Schlüssel in `symbols` = `yahooSymbol`** aus `app/src/main/assets/universe.json`
  (inkl. `.DE`/`.PA`-Suffix, z. B. `BRK-B`). Das Anzeigesymbol steht in `symbol`.
- Eine Zeile pro Symbol (kompakt, ohne Zeilenumbrüche innerhalb eines Symbols).
- `counts` = Abdeckung dieses Laufs.
- `historyCheck` = Diagnose der Kursreihen-Prüfung: Schwellen sowie die Listen
  der ersetzten (`replaced`: Originalsymbol → Ersatzsymbol) und der
  weggelassenen (`dropped`: Symbol → Begründung) Reihen. Meist leer.

### Universum: Indizes und Markierung `Depot`

`universe.json` (lokal im Projekt, weder auf `main` noch Teil der Datei) führt je Symbol `indices`:
`S&P 500`, `Nasdaq-100`, `DAX`, **neu `MDAX`, `SDAX`, `TecDAX`** sowie
**`Depot`** für die vom Betreiber genannten Titel (BB Biotech, CTS Eventim,
Traton, Knorr-Bremse, Porsche AG, thyssenkrupp). Steht ein Titel in mehreren
Indizes, sind dort alle aufgeführt (z. B. `["DAX", "TecDAX"]`). Die Datei selbst
enthält nur die flachen Symboldatensätze; die Index-Zuordnung bleibt in
`universe.json`.

Neue Universumsfelder:

| Feld | Typ | Bedeutung |
|---|---|---|
| `historyFrom` | string | optional: Yahoo-Symbol einer Ersatzlinie (z. B. `BION.SW` für `BBZA.DE`). Wird nur verwendet, wenn die eigene Kursreihe die Prüfung unten nicht besteht. |

## Symbol-Datensatz (flach, Felder direkt am Symbol)

### Identität und Handelsplatz

| Feld | Typ | Bedeutung |
|---|---|---|
| `symbol` | string | Anzeigesymbol aus `universe.json` (z. B. `BRK.B`, `SAP.DE`) |
| `name` | string | Anzeigename aus `universe.json` |
| `currency` | string | ISO-Währung des Kurses (`EUR`, `USD`, …) |
| `exchange` | string | Handelsplatz, z. B. `XETRA`, `NasdaqGS`, `NYSE` |
| `priceSource` | string | Quellenbezeichnung der Kursdaten: `Yahoo Finance Chart (inoffiziell, verzögert)`, `Stooq (Fallback, Tageskerzen)` oder bei Ersatzreihen `Yahoo Finance Chart BION.SW (Ersatzreihe; Originalreihe BBZA.DE unbrauchbar)` |
| `historyFrom` | string | nur bei ersetzten Reihen: Symbol der verwendeten Ersatzlinie (z. B. `BION.SW`) |
| `historyCheck` | object | nur wenn die eigene Kursreihe die Prüfung nicht bestand: `status` (`replaced`/`dropped`), `rules` (z. B. `["flat","zerovol","jump"]`), `detail` (Klartext), bei `replaced` zusätzlich `original`, `used` |

### Aktueller Kurs (letzter Handelstag, verzögert)

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `price` | number | Währung | letzter Kurs (`regularMarketPrice`) |
| `prevClose` | number | Währung | letzter vollständiger Schluss aus `history` (bei `intraday: true` der Schluss des letzten Balkens, sonst der Schluss des vorherigen Handelstags); ohne `history` Rückfall auf quoteSummary |
| `open`, `dayHigh`, `dayLow` | number | Währung | Tagesspanne des letzten Handelstags |
| `volume` | int | Stück | Volumen des letzten Handelstags |
| `marketTime` | int | Unix-Sekunden | Zeitstempel des Kurses (Live-Stand) |
| `intraday` | boolean (optional) | – | `true`, wenn `price` ein Live-Kurs aus einem angefangenen Handelstag ist (letzter Chart-Balken war ein Teilbalken und wurde nicht in `history` übernommen). Teilbalken nur, wenn der Abrufzeitpunkt `now` im Handelsfenster liegt und der letzte Balken der heutige Tag in Börsenzeit ist (siehe Hinweise bei `history`); fehlt = `false` |
| `intradayTime` | int (optional) | Unix-Sekunden | nur bei `intraday: true`: Zeitstempel des Live-Kurses (= `marketTime`) |
| `week52High`, `week52Low` | number | Währung | 52-Wochen-Spanne |

### Kurshistorie `history` (Tageskerzen, kompakt)

Spaltenarrays statt Objekten je Tag, aufsteigend nach Datum, **unbereinigt
(kein Split-/Dividenden-Adjustment)**, letzte `n` Handelstage:

| Feld | Typ | Bedeutung |
|---|---|---|
| `n` | int | Anzahl Balken: 250 Handelstage für alle Symbole (seit 29.12.2026; `fullRule: all`), mindestens so viele wie Yahoo liefert |
| `fromDay`, `toDay` | int | erster/letzter Tag als **epochDay** (Tage seit 1970-01-01, Datum in Börsenzeitzone) |
| `t` | int[] | **Tagesabstände**: `t[0] = 0`, `t[i]` = Tage seit dem vorherigen Balken. Tag i = `fromDay` + Summe `t[0..i]` |
| `o`, `h`, `l`, `c` | int[] | Open/High/Low/Close **in Cent** der Währung `currency`: Kurs = Wert / 100 |
| `v` | int[] | Volumen **in Tausend Stück**: Volumen = Wert × 1000; `0` = kein Volumen geliefert |

Kotlin-Beispiel (org.json):

```kotlin
val h = sym.getJSONObject("history")
val t = h.getJSONArray("t"); val o = h.getJSONArray("o"); val hi = h.getJSONArray("h")
val lo = h.getJSONArray("l"); val c = h.getJSONArray("c"); val v = h.getJSONArray("v")
var day = h.getLong("fromDay")
val bars = (0 until h.getInt("n")).map { i ->
    day += t.getInt(i)                       // t[0] = 0 -> erster Tag = fromDay
    Bar(
        epochSeconds = LocalDate.ofEpochDay(day).atStartOfDay(ZoneOffset.UTC).toEpochSecond(),
        open = o.getInt(i) / 100.0, high = hi.getInt(i) / 100.0,
        low = lo.getInt(i) / 100.0, close = c.getInt(i) / 100.0,
        volume = v.getLong(i) * 1000L
    )
}
```

Hinweise: Ein **angefangener Handelstag** (Teilkerze) wird seit SF-005 nicht
mehr in `history` übernommen. Ein Teilbalken liegt nur vor, wenn der
Abrufzeitpunkt `now` im laufenden Handelsfenster liegt
(`currentTradingPeriod.regular.start` ≤ `now` < `end`) und der letzte Balken
der heutige Tag in Börsenzeit ist (`epoch_day(now, gmtoffset)`); zusätzlich
muss `regularMarketTime` im Handelsfenster liegen
(`start` ≤ `regularMarketTime` < `end`) und der letzte Balken zu diesem Tag
gehören. Dann endet `history` mit dem letzten vollständigen Schluss; der
Live-Kurs steht nur in `price` (`intraday: true`, `intradayTime`). Außerhalb
des Handelsfensters, am Wochenende und an Feiertagen – etwa im 07:15-, 08:15-
und 23:00-Lauf oder am Samstag, wenn Yahoo das Meta des letzten Handelstags
liefert – bleibt der letzte Schluss ein voller Balken (`intraday: false`).
Ohne `currentTradingPeriod` gilt konservativ: letzter Balken am heutigen Tag
(Börsenzeit, `gmtoffset`), am Tag von `regularMarketTime` und
`regularMarketTime` nicht 00:00 UTC. Stooq-Ersatzreihen sind ausgenommen.
Bei einem vollständigen letzten Tag heilt die High/Low-Korrektur weiter wie
bisher (`high = max(o,h,l,c)`, `low = min(o,l,h,c)`), nie bei einem
angefangenen. `t` ist das Kalenderdatum der Börsensitzung.
### Kursreihen-Prüfung und Ersatzlinien (`historyCheck`, `historyFrom`)

Jede Kursreihe wird vor der Ausgabe geprüft. Als **unbrauchbar** gilt sie, wenn
mindestens eine dieser Schwellen überschritten ist (Konstanten
`HISTORY_*` in `tools/marketdata.py`):

| Regel | Schwelle | Bedeutung |
|---|---|---|
| `flat` | > 20 % | über 20 % der Schlusskurse sind identisch: entweder entfallen mehr als 20 % aller Tage auf denselben Schlusskurs oder mehr als 20 % der Tagespaare sind unverändert (eingefrorene Reihe) |
| `zerovol` | > 30 % | über 30 % der Tage haben Volumen 0 – **nur Aktien**, nicht ETFs, Indizes oder Fonds (dort ist Volumen 0 normal) |
| `jump` | > 40 % | einzelner Tagessprung über 40 % **ohne echten Vorgänger**: der vorherige Balken fehlt (Lücke von mehr als 7 Tagen) oder ist selbst eingefroren (mindestens 3 gleiche Schlusskurse in Folge) |
| `empty` | – | weniger als 2 Kurse |

Ist eine Reihe unbrauchbar, greift in dieser Reihenfolge:

1. **Ersatzlinie (`historyFrom` im Universum)**: Kerzen, Kurs (`price`,
   `prevClose`, `open`, `dayHigh`, `dayLow`, `volume`, `marketTime`,
   `week52High`, `week52Low`), `currency` und `exchange` kommen aus der
   Ersatzlinie; `priceSource` nennt Ersatz- und Originalsymbol, zusätzlich steht
   `historyFrom` am Symbol. Die Fundamentaldaten (`marketCap`, KGV, Dividende,
   Kursziel, Schätzungen …) bleiben vom **Original** (eigene Währung, siehe
   `financialCurrency`/`targetCurrency`). Beispiel: `BBZA.DE` (Xetra, EUR)
   liefert bei Yahoo eine eingefrorene Reihe (249 von 250 Tagen 33,40 EUR,
   Volumen 0); verwendet wird `BION.SW` (SIX Swiss, CHF) – `currency: "CHF"`,
   `history` und `price` in CHF.
2. **Keine oder ebenfalls unbrauchbare Ersatzlinie**: `history` fehlt komplett
   (keine erfundene oder geglättete Reihe), `errors.history` nennt den Grund,
   `historyCheck.status` = `"dropped"`. Die App soll für solche Symbole weder
   rechnen noch zeichnen.

Reihen, die die Prüfung bestehen, bekommen weder `historyCheck` noch
`historyFrom` – die Datei bleibt für sie unverändert. `counts` führt
`withHistoryReplaced` und `withHistoryDropped`; `historyCheck` (am
Kopf der Datei) listet die betroffenen Symbole.

### Fundamentaldaten (Bewertung, Wachstum, Profitabilität, Bilanz)

Alle Beträge in `financialCurrency` (US-Werte USD, DAX-Werte EUR).

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `marketCap` | int | Währung | Marktkapitalisierung |
| `enterpriseValue` | int | Währung | Unternehmenswert |
| `trailingPE` | number | Vielfaches | KGV auf Basis der letzten 12 Monate (fehlt bei Verlust) |
| `forwardPE` | number | Vielfaches | KGV auf Basis der Analystenschätzung |
| `pegRatio` | number | Vielfaches | PEG-Verhältnis (Yahoo-Definition) |
| `priceToBook` | number | Vielfaches | KBV |
| `priceToSales` | number | Vielfaches | KUV (Umsatz der letzten 12 Monate) |
| `trailingEps` | number | Währung/Aktie | Gewinn je Aktie, letzte 12 Monate |
| `forwardEps` | number | Währung/Aktie | erwarteter Gewinn je Aktie |
| `bookValue` | number | Währung/Aktie | Buchwert je Aktie |
| `totalRevenue` | int | Währung | Umsatz (letzte 12 Monate) |
| `grossProfits` | int | Währung | Bruttogewinn |
| `ebitda` | int | Währung | EBITDA |
| `netIncome` | int | Währung | Nettogewinn (anteilig Stammaktionäre) |
| `freeCashflow` | int | Währung | freier Cashflow |
| `operatingCashflow` | int | Währung | operativer Cashflow |
| `revenueGrowth` | number | Anteil | Umsatzwachstum (Jahr) |
| `earningsGrowth` | number | Anteil | Gewinnwachstum (Jahr) |
| `earningsQuarterlyGrowth` | number | Anteil | Gewinnwachstum gegenüber Vorjahresquartal |
| `profitMargins` | number | Anteil | Nettomarge |
| `operatingMargins` | number | Anteil | operative Marge |
| `grossMargins` | number | Anteil | Bruttomarge |
| `returnOnEquity` | number | Anteil | Eigenkapitalrendite |
| `returnOnAssets` | number | Anteil | Gesamtkapitalrendite |
| `debtToEquity` | number | Prozent | Verschuldungsgrad (Yahoo: 89,85 = 89,85 %) |
| `currentRatio` | number | Vielfaches | Liquidität 3. Grades |
| `beta` | number | Vielfaches | Beta (5 Jahre, monatlich) |
| `sharesOutstanding` | int | Stück | ausstehende Aktien |
| `floatShares` | int | Stück | Streubesitz |
| `averageVolume` | int | Stück | durchschnittliches Tagesvolumen (3 Monate) |
| `financialCurrency` | string | ISO | Währung der Fundamentaldaten |

### Dividende

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `dividendYieldPct` | number | **Prozent** | Dividendenrendite, z. B. `1.72` = 1,72 %; `0` = zahlt keine Dividende |
| `dividendRate` | number | Währung/Aktie | Jahresbetrag je Aktie; `0` = keine Dividende |
| `payoutRatio` | number | Anteil | Ausschüttungsquote |
| `exDividendDate` | int | Unix-Sekunden | Ex-Dividenden-Termin |
| `dividendDate` | int | Unix-Sekunden | Auszahlungstermin (falls Yahoo ihn liefert) |

### Analysten: Kursziel und Konsens

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `targetPrice` | number | `targetCurrency` | mittleres Analysten-Kursziel (Yahoo `targetMeanPrice`) |
| `targetMedian`, `targetHigh`, `targetLow` | number | `targetCurrency` | Median, Höchst-, Tiefstziel |
| `targetCurrency` | string | ISO | Währung der Kursziele |
| `analystCount` | int | Anzahl | Anzahl der Analysten |
| `recommendationKey` | string | – | `strongbuy`, `buy`, `hold`, `underperform`, `sell`, `none` |
| `recommendationMean` | number | 1–5 | Empfehlungsschnitt (1 = Strong Buy, 5 = Strong Sell) |
| `strongBuy`, `buy`, `hold`, `sell`, `strongSell` | int | Anzahl | Rating-Verteilung des jüngsten Monats |
| `ratingsPeriod` | string | – | Zeitfenster der Verteilung, z. B. `0m` (aktueller Monat) |

### Analysten-Revisionen

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `upgrades30d`, `downgrades30d` | int | Anzahl | Rating-Hoch-/Herabstufungen der letzten 30 Tage |
| `upgrades90d`, `downgrades90d` | int | Anzahl | dasselbe für 90 Tage |
| `ratings` | array | – | die letzten Rating-Änderungen (max. 5, letzte 60 Tage, nur echte Änderungen) |
| `estimates` | object | – | EPS-Schätzungen und EPS-Revisionen je Zeitraum (siehe unten) |

Die Zähler `upgrades*`/`downgrades*` gibt es nur, wenn Yahoo eine
Rating-Historie liefert (bei US-Werten fast immer, bei `.DE`-Werten selten).

`ratings[]`-Eintrag:

| Feld | Typ | Bedeutung |
|---|---|---|
| `d` | int | Tag als epochDay (wie `history.fromDay`) |
| `firm` | string | Analystenhaus |
| `from`, `to` | string | bisheriges/neues Rating im Originaltext (z. B. `Buy`, `Overweight`, `Hold`) |
| `a` | string | Aktion: `up` (Upgrade), `down` (Downgrade), `init` (Neubewertung), `main` (bestätigt), `reit` (wiederholt) |
| `pt` | number | neues Kursziel (falls genannt) |
| `ptPrev` | number | vorheriges Kursziel (falls genannt; `0` = keines vorhanden) |

`estimates` – Schlüssel sind Yahoos Zeiträume: `0q` (aktuelles Quartal),
`+1q` (nächstes Quartal), `0y` (aktuelles Geschäftsjahr), `+1y` (nächstes Geschäftsjahr):

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `endDate` | string | ISO-Datum | Ende des Zeitraums |
| `eps` | number | Währung/Aktie | durchschnittliche EPS-Schätzung |
| `epsGrowth` | number | Anteil | erwartetes EPS-Wachstum |
| `analysts` | int | Anzahl | Anzahl der EPS-Schätzer |
| `epsTrend` | object | – | `cur`, `d30`, `d90`: EPS-Schätzung heute / vor 30 / vor 90 Tagen |
| `revUp7`, `revDown7` | int | Anzahl | EPS-Schätzungen, die in 7 Tagen nach oben/unten revidiert wurden |
| `revUp30`, `revDown30` | int | Anzahl | dasselbe für 30 Tage |
| `revUp90`, `revDown90` | int | Anzahl | dasselbe für 90 Tage (liefert Yahoo selten) |

### Quartalstermin

| Feld | Typ | Einheit | Bedeutung |
|---|---|---|---|
| `earningsDate` | int | Unix-Sekunden | nächster Quartalstermin (Datum der Veröffentlichung) |
| `earningsDateEnd` | int | Unix-Sekunden | nur wenn Yahoo einen Zeitraum (zwei Termine) nennt |
| `earningsDateIsEstimate` | bool | – | `true` = Termin ist geschätzt, nicht bestätigt |

Der Termin kann in der Vergangenheit liegen, wenn Yahoo ihn noch nicht
aktualisiert hat – die App sollte `earningsDate >= heute` prüfen.

### News-Block `news` und `newsCount` (Schlagzeilen, auf Ernstes gefiltert)

Je Lauf werden für **alle 678 Symbole** die Schlagzeilen der letzten
**48 Stunden** geholt und auf ernste Ereignisse gefiltert. Nur Treffer landen
in der Datei; normale Berichte, Kurskommentare und Analysten-Bestätigungen
werden weggelassen, damit die Datei klein bleibt.

| Feld | Typ | Bedeutung |
|---|---|---|
| `newsCount` | int | Anzahl aller Schlagzeilen der letzten 48 Stunden für dieses Symbol (vor dem Ernst-Filter, Dubletten entfernt); `0` = keine Schlagzeile gefunden |
| `news` | array | max. **5** relevante Meldungen, nur wenn mindestens eine Treffer war (sonst fehlt das Feld) |

`news[]`-Eintrag (neueste zuerst; bei mehr als 5 Treffern zuerst die schwersten):

| Feld | Typ | Bedeutung |
|---|---|---|
| `t` | int | Veröffentlichungszeitpunkt, Unix-Sekunden (UTC) |
| `titel` | string | Schlagzeile im Originaltext (max. 200 Zeichen) |
| `quelle` | string | Verlag (z. B. `Reuters`, `24/7 Wall St.`); beim RSS-Feed, der keinen Verlag nennt, der Host der Meldung (z. B. `Yahoo Finance`) |
| `url` | string | Link zur Meldung, ohne Tracking-Parameter (`?…` entfernt); kann leer sein |
| `kategorie` | string | siehe Tabelle unten |
| `schwere` | string | `hoch`, `mittel`, `niedrig` |
| `richtung` | string | `negativ`, `positiv`, `neutral` |

Kategorien (erste passende Regel gewinnt, schwerste zuerst; erkannt werden
deutsche und englische Schlagzeilen):

| `kategorie` | `schwere` | `richtung` | erkannt an z. B. |
|---|---|---|---|
| `insolvenz` | hoch | negativ | Insolvenz, Insolvenzantrag, Pleite, Chapter 11, stark verschuldet |
| `bilanzskandal` | hoch | negativ | Bilanzskandal, Bilanzfälschung, Betrug(sverdacht), Restatement, Unregelmäßigkeiten, SEC probe |
| `gewinnwarnung` | hoch | negativ | Gewinnwarnung, profit warning, earnings warning |
| `verlustwarnung` | hoch | negativ | Verlustwarnung, warns of loss, expects loss, rote Zahlen |
| `ausblick-zurueckgezogen` | hoch | negativ | Ausblick/Prognose zurückgezogen, withdraws guidance, zieht Ausblick zurück |
| `dividendenkuerzung` | hoch | negativ | Dividendenkürzung, Dividende gekürzt/gestrichen/ausgesetzt, cuts/suspends dividend |
| `prognose-gesenkt` | hoch | negativ | Prognose gesenkt, senkt Prognose, cuts/lowers outlook/guidance |
| `umsatz-einbruch` | hoch | negativ | Umsatz bricht ein/fällt/verfehlt, revenue plunges/misses |
| `gewinn-einbruch` | hoch | negativ | Gewinn bricht ein/fällt, verfehlte Zahlen, profit plunges, earnings miss |
| `chef-abgang` | hoch | negativ | CEO/CFO/Chef tritt zurück oder geht, steps down, resigns, Aufhebungsvereinbarung |
| `rueckruf` | mittel | negativ | Rückruf, Produktionsstopp, ruft … zurück, recall, halts production |
| `kapitalerhoehung` | mittel | negativ | Kapitalerhöhung, Verwässerung, share offering, dilution, issues new shares |
| `kartellblockade` | mittel | negativ | Kartellamt prüft/blockiert, antitrust, blockiert Fusion/Übernahme |
| `klage` | mittel | negativ | Sammelklage, Klage, Ermittlung, Untersuchung, Razzia, lawsuit, probe, investigation |
| `herabstufung` | mittel | negativ | herabgestuft, senkt … auf 'Hold'/'Sell', downgrade, rät zum Verkauf |
| `uebernahme` | mittel | positiv | Übernahme, Übernahmeangebot, übernimmt/übernehmen, Fusion, acquires, merger, buyout |
| `fuehrungswechsel` | niedrig | neutral | neuer CEO/CFO/Finanzchef, ernennt, appoints new CEO |
| `vorsichtiger-ausblick` | mittel | negativ | vorsichtiger Pre-Close-Call, vorsichtiger Ton/Ausblick, überraschend vorsichtig, cautious tone/outlook, tones down, warns of higher costs, enttäuschende Volumina |
| `kursziel-gesenkt` | niedrig | negativ | Kursziel gesenkt, senkt Kursziel, cuts price target, Ziel runter |

Dateigröße: Die Datei darf durch den News-Block um höchstens etwa 400 KB
wachsen. Dafür gibt es eine Obergrenze von **1.000 Meldungen insgesamt**
(`MAX_TOTAL_ITEMS` in `tools/news.py`); wird sie an einem sehr nachrichtenreichen
Tag überschritten, fallen zuerst die niedrigsten Schweregrade und dann die
ältesten Meldungen weg (`newsCount` bleibt unverändert).

`counts` enthält dazu `withNews` (Symbole mit mindestens einer Meldung) und
`withNewsHigh` (Symbole mit mindestens einer Meldung der Schwere `hoch`).

Grenzen: Der Filter arbeitet nur auf **Schlagzeilen** (kein Artikeltext).
Eine ernste Nachricht, die nur im Text steht oder ungewöhnlich formuliert ist,
kann fehlen; ein Treffer kann im Einzelfall übertrieben sein (z. B. nennt eine
Kommentar-Schlagzeile „merger talks“ eines anderen Unternehmens). `news` fehlt
auch dann, wenn es in 48 Stunden keine Schlagzeile gab oder der Abruf scheiterte
– im letzteren Fall steht `errors.news` am Symbol. Für `.DE`-Werte ist der
deutsche RSS-Feed oft dünn (an ruhigen Tagen wenige Meldungen je Symbol).

### Fehlerhinweis

`errors` erscheint nur, wenn ein Datenblock in diesem Lauf nicht geladen
werden konnte oder die Kursreihe unbrauchbar war:
`{"chart": "HTTP 404", "summary": "...", "news": "HTTP 429 (Drosselung)", "history": "Kursreihe unbrauchbar (...); keine Ersatzreihe hinterlegt; Historie weggelassen"}`. Fehlen dann Felder,
fehlen sie nur für dieses Symbol; alle anderen Symbole sind davon unberührt.
Konnte ein Block nicht frisch geladen werden, existiert aber noch der Stand
eines früheren Laufs, wird dieser geliefert und der Eintrag sagt es:
`"chart": "HTTP 429; Daten aus Cache (Abruf 2026-12-29T14:05Z)"`. Ein Symbol
mit `errors` ist also nicht in jedem Fall leer – es kann ein gekennzeichneter
älterer Stand sein.

## Zuordnung zu den App-Klassen (`Models.kt`)

| App-Feld | Datei-Feld |
|---|---|
| `ScanResult.currency` / `exchange` | `currency` / `exchange` |
| `ScanResult.priceSource` | `priceSource` |
| `ScanResult.fetchedAtEpochSeconds` | `generatedAtEpoch` (Datei-Stand) |
| `AnalystTargetInfo.targetPrice` / `currency` | `targetPrice` / `targetCurrency` |
| `AnalystTargetInfo.strongBuy` … `strongSell`, `analystCount` | `strongBuy` … `strongSell`, `analystCount` |
| `AnalystConsensus` | `strongBuy`, `buy`, `hold`, `sell`, `strongSell`, `ratingsPeriod` |
| `DividendInfo.yieldPct` | `dividendYieldPct` |
| `DividendInfo.exDateEpochSeconds` / `payDateEpochSeconds` | `exDividendDate` / `dividendDate` |
| `DividendInfo.annualAmountPerShare` / `amountCurrency` | `dividendRate` / `financialCurrency` |
| `Bar` (`domain/Indicators.kt`) | `history.t/o/h/l/c/v` (siehe Dekodier-Beispiel) |
| `ScanResult.analysis` / `score` / `story` / `spritstand` | werden weiterhin lokal aus den Tageskerzen berechnet – nicht Teil dieser Datei |

## Abdeckung (Lauf vom 2026-12-29, 22:00 UTC) und Grenzen

- **678 Symbole**: S&P 500 (503), Nasdaq-100 (101), DAX (40), MDAX (50),
  SDAX (70), TecDAX (30), davon 6 mit `Depot` markiert (BBZA.DE, EVD.DE,
  8TRA.DE, KBX.DE, P911.DE, TKA.DE); nach Markt 518 US und 160 deutsche Werte
  (Indizes überschneiden sich, z. B. DAX/TecDAX).
- **677 von 678** mit Kurshistorie, **678 von 678** mit Kurs und
  Fundamentaldaten. 1 Ersatzreihe (`BBZA.DE` → `BION.SW`), 1 Historie
  weggelassen (`ADV.DE`), 1 Symbol mit Fehlereintrag (`ADV.DE`,
  `errors.history`).
- Historie: 250 Handelstage für 669 Symbole; kürzere Reihen bei 8 (ANT 27,
  VYLR 62, 1AST.DE 92, HONA 137, SPCX 138, V1NC.DE 141, FDXF 150, OBCK.DE 234).
  Dateigröße 6.578.964 Bytes Klartext (6,27 MB), verschlüsselt auf Branch
  `daten` 6.578.997 Bytes – deutlich unter dem App-Limit von 20 MB.
- News-Block (Lauf 29.12.2026, 22:00 UTC): 678 von 678 Symbolen abgefragt,
  0 Fehler; 2.069 Schlagzeilen der letzten 48 h gefunden (US 1.999, `.DE` 70),
  davon 26 als ernst eingestuft bei 22 Symbolen (`schwere` hoch 4, mittel 21,
  niedrig 1; Kategorien: Herabstufung 9, Übernahme 6, Gewinneinbruch 3,
  Klage 3, Rückruf 2, je 1 Chef-Abgang, Führungswechsel, Kapitalerhöhung).
  Alle 26 Treffer betreffen US-Werte; der deutsche RSS-Feed liefert an einem
  Werktagabend 70 Schlagzeilen, aber keine mit Ernst-Treffer. Die meisten
  Schlagzeilen sind Kurskommentare und Analysten-Bestätigungen, die der Filter
  bewusst weglässt; an Quartalstagen ist mit deutlich mehr Treffern zu rechnen.
  Der News-Block macht rund 10 KB der Datei aus.
- Rhythmus: fünf Läufe täglich (07:15, 08:15, 13:00, 15:35, 23:00 Berliner Zeit),
  je Lauf ein neuer Stand; auf Branch `daten` liegt immer nur der letzte.
- Kursziel: 672 von 678 (ohne: ERIE, FOX, L, NWS, SLYG.DE, ADV.DE).
- EPS-Schätzungen/Revisionen: 676 (ohne FOX, L); Quartalstermin: 670 (ohne
  ANT, SRT3.DE, FPE3.DE, KSB3.DE, V1NC.DE, 1AST.DE, PCZ.DE, IXX.DE).
- Rating-Änderungen: 514 von 678 – bei US-Werten 504 von 518, bei den deutschen
  Werten nur 1 von 160, weil Yahoo für `.DE`-Symbole meist keine Rating-Historie
  hat. Kursziele, Konsens und EPS-Schätzungen liegen für die DAX-Werte
  vollständig vor.
- KGV fehlt bei 57 Symbolen (Verlust oder Quelle ohne KGV, darunter viele
  Nebenwerte), `earningsGrowth` bei 97 (viele deutsche Werte ohne
  Vorjahresvergleich).
- Kurse **unbereinigt** und **inoffiziell/verzögert** (Yahoo, meist 15–20 min).
- Der Stooq-Fallback ist eingebaut, aber derzeit nicht nutzbar (Stooq liefert
  eine JavaScript-Prüfseite statt CSV); im Lauf 12/2026 kam er 0-mal zum Einsatz.
- Der News-Filter ist schlagzeilenbasiert und bewusst streng: Er findet die
  klaren Fälle (Gewinnwarnung, Herabstufung, Klage, Rückruf, Übernahme …),
  keine Ereignisse, die nur im Artikeltext stehen. Gegenprobe im Lauf 12/2026:
  „Fraud-Fighting“-Ratgeber und „FCC bid“ wurden nachgeschärft und zählen nicht
  mehr als Bilanzskandal bzw. Übernahme.
- Reine Datenbereitstellung, keine Anlageempfehlung.
