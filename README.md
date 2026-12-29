# Roja-Terminal – externe Marktdaten

(c) by Roja 2026

Marktdaten-Datei für die Android-App **Roja-Terminal**:
Kurse/OHLC, Fundamentaldaten, Analysten-Kursziele, Analysten-Revisionen,
Quartalstermine und ein auf ernste Ereignisse gefilterter News-Block
für die **678 Symbole** aus dem App-Universum: S&P 500, Nasdaq-100, DAX,
MDAX, SDAX, TecDAX sowie sechs Titel, die mit `Depot` markiert sind
(BB Biotech, CTS Eventim, Traton, Knorr-Bremse, Porsche AG, thyssenkrupp).
Die Datei wird **fünfmal täglich** neu erzeugt.

**Feste URL für die App (Branch `daten`, verschlüsselt):**

```
https://raw.githubusercontent.com/platinstaub-sudo/roja-terminal-daten/daten/marketdata.bin
```

Die Datei **ergänzt** die normalen Abrufe der App (Yahoo, Alpha Vantage, FMP,
Finnhub), sie ersetzt sie nicht. Sie ist öffentlich abrufbar (ohne Anmeldung,
ohne API-Key), liegt aber **verschlüsselt** vor (AES-256-GCM). Ohne Schlüssel
ist nur ein Byte-Strom ohne lesbare Inhalte abrufbar; die App entschlüsselt
die Datei mit dem eingebetteten Schlüssel (siehe „Verschlüsselung“).

## Wann die Datei neu kommt

| Lauf (Berliner Zeit) | App-Aktualisierung |
|---|---|
| 07:15 | 07:30 |
| 08:15 | 08:30 |
| 13:00 | 13:15 |
| 15:35 | 15:50 |
| 23:00 | 23:15 |

Ein Lauf dauert etwa 10–11 Minuten (678 Symbole; Lauf vom 29.12.2026:
10 min 47 s inklusive Verschlüsselung und Upload), die Datei ist also vor der
jeweiligen App-Aktualisierung fertig. Der Zeitpunkt des letzten Stands steht in
der Datei selbst (`generatedAt`, ISO-UTC, und `generatedAtEpoch`).

## Verschlüsselung (`marketdata.bin`)

Die Datei auf Branch `daten` ist das verschlüsselte JSON, Byte für Byte:

| Bytes | Länge | Inhalt |
|---|---|---|
| 0–4 | 5 | Magic `ROJA1` (ASCII, `52 4F 4A 41 31`) |
| 5–16 | 12 | Nonce, je Lauf zufällig (`os.urandom(12)`) |
| 17 … n−17 | Klartextlänge | Ciphertext (AES-256-GCM, Klartext = `marketdata.json` als UTF-8) |
| n−16 … n−1 | 16 | GCM-Tag (Standard-GCM, hängt am Ciphertext) |

- AAD (authentifizierte Zusatzdaten) = Magic `ROJA1` (5 Bytes).
- Kein Base64, kein Padding: Dateigröße = Klartextgröße + 33 Bytes.
- Schlüssel: 32 Bytes (256 Bit) als Hex in `secret/marketdata.key` (nur lokal
  auf dem Rechner des Betreibers, Verzeichnis 700, Datei 600; Pfad per
  `MARKTDATA_KEY_FILE` überschreibbar). Der Schlüssel liegt **nicht** im
  Repository, nicht in Logs und nicht in den Skripten.
- Entschlüsseln (Kotlin/Android): `Cipher.getInstance("AES/GCM/NoPadding")`,
  `GCMParameterSpec(128, nonce)` mit den Bytes 5–16, `updateAAD("ROJA1")`,
  Schlüssel als `SecretKeySpec(key32, "AES")`; Tag wird automatisch geprüft.
  Bei falschem Schlüssel oder veränderten Bytes schlägt das Entschlüsseln fehl
  (AEAD-`BadPaddingException`), es kommt nie stiller Datenmüll heraus.
- Prüfen auf dem Rechner: `python3 tools/encrypt.py decrypt marketdata.bin marketdata.json`
  (Schlüssel aus `secret/marketdata.key` bzw. `$MARKTDATA_KEY_FILE`).

## Was drin ist

| Block | Felder (Auszug) |
|---|---|
| Kurs / Handelsplatz | `currency`, `exchange`, `price`, `prevClose`, `open`, `dayHigh`, `dayLow`, `volume`, `marketTime`, `week52High`, `week52Low`, `priceSource` |
| Kurshistorie | `history`: `t`, `o`, `h`, `l`, `c`, `v` als Spaltenarrays (250 Handelstage für 669 der 677 Symbole mit Historie) |
| Reihenprüfung | `historyFrom` (Ersatzsymbol), `historyCheck` (`replaced`/`dropped`, Regeln, Klartext), `errors.history` |
| Fundamentaldaten | `marketCap`, `trailingPE`, `forwardPE`, `pegRatio`, `priceToBook`, `priceToSales`, `trailingEps`, `forwardEps`, `totalRevenue`, `ebitda`, `freeCashflow`, `revenueGrowth`, `earningsGrowth`, `profitMargins`, `operatingMargins`, `grossMargins`, `returnOnEquity`, `returnOnAssets`, `debtToEquity`, `beta`, `sharesOutstanding`, `floatShares`, `averageVolume` … |
| Dividende | `dividendYieldPct` (Prozent), `dividendRate`, `payoutRatio`, `exDividendDate`, `dividendDate` |
| Analysten | `targetPrice`, `targetMedian`, `targetHigh`, `targetLow`, `analystCount`, `recommendationKey`, `recommendationMean`, `strongBuy` … `strongSell` |
| Revisionen | `upgrades30d`, `downgrades30d`, `upgrades90d`, `downgrades90d`, `ratings[]` (letzte 5 Änderungen, 60 Tage), `estimates` (EPS-Schätzung, Wachstum, `epsTrend`, `revUp30`/`revDown30` … je Zeitraum `0q`, `+1q`, `0y`, `+1y`) |
| Quartalstermin | `earningsDate`, `earningsDateEnd`, `earningsDateIsEstimate` |
| News | `newsCount` (alle Schlagzeilen der letzten 48 h), `news[]` mit max. 5 relevanten Meldungen: `t`, `titel`, `quelle`, `url`, `kategorie`, `schwere` (`hoch`/`mittel`/`niedrig`), `richtung` (`negativ`/`positiv`/`neutral`) |

Vollständiges Schema mit Typen, Einheiten und Kotlin-Dekodierbeispiel:
[SCHEMA.md](SCHEMA.md).

### Kursreihen-Prüfung und Ersatzlinien

Jede Kursreihe wird vor der Ausgabe geprüft. Als **unbrauchbar** gilt sie, wenn
mehr als **20 %** der Schlusskurse identisch sind (eingefrorene Reihe), bei
**Aktien** mehr als **30 %** der Tage Volumen 0 haben (nicht bei ETFs, Indizes
oder Fonds) oder ein einzelner Tagessprung über **40 %** auftritt, ohne dass es
einen echten Vorgänger gibt (der vorherige Balken fehlt oder ist selbst
eingefroren). Weniger als 2 Kurse gelten ebenfalls als unbrauchbar.

Dann greift:

1. **Ersatzlinie** aus dem Universum (`historyFrom`, derzeit nur
   `BBZA.DE` → `BION.SW`): Kerzen, Kurs, Währung und Handelsplatz kommen aus
   der Ersatzlinie; `priceSource` nennt sie ausdrücklich
   (`Yahoo Finance Chart BION.SW (Ersatzreihe; Originalreihe BBZA.DE unbrauchbar)`),
   `currency` ist dann `CHF`. Fundamentaldaten (Marktkapitalisierung, KGV,
   Dividende, Kursziel) bleiben vom Original `BBZA.DE`.
2. **Historie weglassen**, wenn keine Ersatzlinie hinterlegt oder diese
   ebenfalls unbrauchbar ist: `history` fehlt, `historyCheck.status` ist
   `"dropped"`, `errors.history` nennt den Grund. Es wird nichts erfunden und
   nichts geglättet. Die App soll für solche Symbole nicht rechnen und nicht
   zeichnen.

Reihen, die die Prüfung bestehen, haben weder `historyCheck` noch
`historyFrom`. Die vollständige Liste der betroffenen Symbole steht am
Dateikopf unter `historyCheck.replaced` / `historyCheck.dropped` und in
`counts.withHistoryReplaced` / `counts.withHistoryDropped`.

Im Lauf vom 29.12.2026 (678 Symbole):

| Symbol | Befund | Ergebnis |
|---|---|---|
| `BBZA.DE` (BB Biotech) | 100 % identische Schlusskurse (249 von 250 Tagen 33,40 EUR, 248 von 249 Tagen unverändert), 249 von 250 Tagen Volumen 0, Tagessprung 33,40 → 65,10 (+95 %) ohne echten Vorgänger | **ersetzt** durch `BION.SW`: 250 Tage, 41,40–61,10 CHF, Kurs 60,50 CHF, Volumen vorhanden |
| `ADV.DE` (Adtran Networks) | 51 % identische Schlusskurse (39 von 250 Tagen bei 23,00 EUR, 127 von 249 Tagen unverändert, nur 29 verschiedene Kurse) | **Historie weggelassen**, keine Ersatzlinie; Kurs und Fundamentaldaten weiter vorhanden |

### News-Block

Jeder Lauf holt für **alle 678 Symbole** die Schlagzeilen der letzten
**48 Stunden** und filtert sie auf ernste Ereignisse: Gewinnwarnung, Prognose
gesenkt, Umsatz-/Gewinneinbruch, Verlustwarnung, Rücktritt von CEO/CFO,
Bilanzskandal/Betrugsverdacht, Untersuchung/Klage, Insolvenz,
Kapitalerhöhung, Dividendenkürzung, Ausblick zurückgezogen, Rückruf/
Produktionsstopp, Herabstufung, Übernahmeangebot (positiv),
kartellrechtliche Blockade, Führungswechsel, Kursziel gesenkt – deutsch und
englisch. Jede Meldung bekommt `kategorie`, `schwere` und `richtung`; nur
Treffer kommen in die Datei (max. 5 je Symbol, die schwersten zuerst,
innerhalb gleicher Schwere die neuesten). `newsCount` nennt, wie viele
Schlagzeilen es in 48 h insgesamt gab. Die Kategorietabelle steht in
[SCHEMA.md](SCHEMA.md#news-block-news-und-newscount-schlagzeilen-auf-ernstes-gefiltert).

- Abrufweg: Yahoo-Finance-Suche (`v1/finance/search?q=SYMBOL&newsCount=10&quotesCount=0`)
  je Symbol; liefert sie nichts, Yahoos News-RSS je Symbol (deutsch für
  `.DE`-Werte, englisch für US-Werte). Kostenlos, ohne Key, inoffiziell.
- Der News-Abruf läuft **parallel** zum Kurs-/Fundamentaldaten-Abruf in zwei
  Threads mit 0,6 s Pause je Anfrage (bei HTTP 429 wird automatisch langsamer)
  und verlängert den Lauf nicht: im Lauf 29.12.2026 rund 4,3 Minuten.
- Scheitert ein Abruf, bleibt das Symbol ehrlich leer und bekommt
  `errors.news`; erfundene Meldungen gibt es nicht. Der News-Cache
  (`cache/news/`) folgt derselben Regel wie der übrige Cache (`--cache-hours`,
  `--resume`).
- Die Datei wächst durch den News-Block nur um einen Bruchteil: im Lauf vom
  29.12.2026 um 26 Meldungen bei 22 Symbolen (rund 10 KB). Zur Sicherheit ist die Zahl der
  Meldungen insgesamt auf 1.000 gedeckelt (rund 400 KB); darüber fallen zuerst
  die niedrigsten Schweregrade weg.
- `counts.withNews` / `counts.withNewsHigh` zeigen, wie viele Symbole eine
  Meldung bzw. eine Meldung der Schwere `hoch` haben.

Kurz zur Kodierung: `history.fromDay` ist der erste Tag als Tage seit
1970-01-01 (epochDay), `history.t` enthält die Tagesabstände (`t[0] = 0`),
`history.o/h/l/c` sind ganzzahlig in **Cent** (Kurs = Wert / 100), `history.v`
in **Tausend Stück**. Fehlende Felder bedeuten „keine Daten“ – es wird nichts
geschätzt oder aufgefüllt.

## Aufbau des Repositorys

| Branch | Inhalt | Ablage |
|---|---|---|
| `main` | `README.md`, `SCHEMA.md`, `tools/` | Doku und Skripte, per Contents-API |
| `daten` | **nur** `marketdata.bin` (verschlüsselt) | je Lauf ein einzelner Commit ohne Eltern, per Force-Push |

Der Branch `daten` enthält immer genau einen Stand (eine Datei, ein Commit).
Alte Stände bleiben nicht als Historie liegen; das Repository wächst dadurch
nicht mit jedem Lauf. Die App liest ausschließlich die raw-URL oben.

| Datei (Branch `main`) | Inhalt |
|---|---|
| `SCHEMA.md` | vollständige Feldbeschreibung |
| `tools/marketdata.py` | Generator: Abruf (Drosselung, Cache-Reserve), Reihenprüfung, Bau der Datei |
| `tools/news.py` | News-Block: Schlagzeilen abrufen, Ernst-Filter, Kategorien |
| `tools/upload.py` | Upload: Doku auf `main`, Datendatei als Orphan-Commit auf `daten` |
| `tools/validate.py` | Prüfung der Datei (Struktur, OHLC, Abdeckung, `historyCheck`) |
| `tools/encrypt.py` | Verschlüsselung/Entschlüsselung (`ROJA1`, AES-256-GCM) |
| `tools/run_daily.sh` | ein kompletter Lauf in einem Befehl |

Das Universum (`universe.json`, 678 Einträge mit `symbol`, `yahooSymbol`,
`name`, `indices`, `market`, `sector`, `isin`, `wkn`, bei Bedarf `historyFrom`)
liegt wie bisher nur lokal im Projektordner `/workspace/roja-daten/` und wird
nicht hochgeladen.

## Wie die Datei entsteht

Quellen sind **kostenlos und ohne API-Key**: Yahoo Finance (v8 `chart` für
Tageskerzen, v10 `quoteSummary` für Fundamentaldaten, Analysten, Revisionen,
Quartalstermine) und – nur falls Yahoo gar keine Kerzen liefert – Stooq als
CSV-Fallback (Stooq liefert derzeit eine JavaScript-Prüfseite statt CSV; der
Fallback ist deshalb praktisch nicht nutzbar, im Lauf 12/2026: 0 Symbole).
Abgerufen wird gedrosselt (ca. 0,9 s je Symbol, rund 1.360 Anfragen je Lauf)
mit Wiederholung bei HTTP 429; ein Lauf über alle 678 Symbole dauert etwa
10–11 Minuten. Die News (Yahoo-Suche bzw. RSS, siehe oben) laufen parallel in
zwei eigenen Threads und sind nach etwa 4–5 Minuten fertig.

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

Am Ende des Laufs verschlüsselt `upload.py` das lokale `marketdata.json`
(bleibt als Zwischenprodukt liegen) mit dem Schlüssel aus
`secret/marketdata.key` zu `marketdata.bin` und lädt nur diese auf den Branch
`daten`; fehlt der Schlüssel, bricht der Upload ab und es wird nichts
hochgeladen. Im Klartext geht die Datei nicht ins Repository.

Der Lauf ist ohne Rückfragen lauffähig und idempotent: unveränderte Dateien
werden nicht erneut hochgeladen, ein zweiter Lauf zur selben Minute startet
nicht parallel (Lock-Datei), am Ende stehen Zeitstempel, Dateigröße und
Abdeckung; die vollständige Statistik landet in `last_run.json` (lokal, nicht
im Repo) und `run.log`.

## Abdeckung und Grenzen (Lauf vom 2026-12-29, 22:00 UTC)

- **678 Symbole** im Universum: S&P 500 (503), Nasdaq-100 (101), DAX (40),
  MDAX (50), SDAX (70), TecDAX (30), davon 6 mit `Depot` markiert; nach Markt
  518 US und 160 deutsche Werte (Indizes überschneiden sich, z. B. DAX/TecDAX).
- **677 von 678** mit Kurshistorie, **678 von 678** mit Kurs und
  Fundamentaldaten. 1 Symbol mit Fehlereintrag (`ADV.DE`, Historie
  weggelassen), 1 mit Ersatzreihe (`BBZA.DE` → `BION.SW`).
- Dateigröße: 6.578.964 Bytes Klartext (6,27 MB), verschlüsselt 6.578.997
  Bytes – deutlich unter dem App-Limit von 20 MB. Der Zuwachs gegenüber dem
  Stand mit 558 Symbolen (5,60 MB) kommt von den 120 zusätzlichen Titeln.
- Historie: 250 Handelstage für 669 Symbole; kürzere Reihen (neu gelistete
  oder dünn gehandelte Werte) bei 8: ANT (27), VYLR (62), 1AST.DE (92), HONA
  (137), SPCX (138), V1NC.DE (141), FDXF (150), OBCK.DE (234).
- News-Block (Lauf 29.12.2026, 22:00 UTC): 678 Symbole abgefragt, 0 Fehler,
  2.069 Schlagzeilen der letzten 48 h gefunden (US 1.999, `.DE` 70); 26 als
  ernst eingestuft bei 22 Symbolen, davon 4 mit Schwere `hoch`.
- Kursziel: 672 von 678 (ohne ERIE, FOX, L, NWS, SLYG.DE, ADV.DE).
  EPS-Schätzungen: 676 (ohne FOX, L); Quartalstermin: 670 (ohne ANT, SRT3.DE,
  FPE3.DE, KSB3.DE, V1NC.DE, 1AST.DE, PCZ.DE, IXX.DE).
- Rating-Änderungen: 514 von 678 – bei US-Werten 504 von 518, bei den
  deutschen Werten nur 1 von 160, weil Yahoo für `.DE`-Symbole meist keine
  Rating-Historie hat. Kursziele, Konsens und EPS-Schätzungen liegen für die
  DAX-Werte vollständig vor.
- KGV fehlt bei 57 Symbolen (Verlust oder Quelle ohne KGV, darunter viele
  Nebenwerte), `earningsGrowth` bei 97 (viele deutsche Werte ohne
  Vorjahresvergleich).
- Kurse sind **unbereinigt** (kein Split-/Dividenden-Adjustment) und wie bei
  Yahoo inoffiziell, also verzögert (meist 15–20 Minuten). Der 13:00-Lauf
  liegt nach der Vormittagssession in Xetra (vor US-Eröffnung), der 15:35-Lauf
  trifft den US-Handel intraday, der 23:00-Lauf die US-Schlusskurse, die
  Morgenläufe (07:15, 08:15) den Stand vor Xetra-Eröffnung.
- `dividendYieldPct: 0` heißt „zahlt keine Dividende“; ein fehlendes Feld
  heißt „Quelle liefert nichts“. Fehlt `history`, ist die Kursreihe unbrauchbar
  und bewusst weggelassen – dann nicht rechnen und nicht zeichnen.
- Reine Datenbereitstellung, keine Anlageempfehlung. Fehler in der Quelle
  werden nicht geglättet.
