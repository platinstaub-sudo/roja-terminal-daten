#!/usr/bin/env bash
# Roja-Terminal – Marktdaten-Lauf (Abruf + Bau + Upload), fünfmal täglich
# (c) by Roja 2026
#
# Termine (Berliner Zeit): 07:15, 08:15, 13:00, 15:35, 23:00 – die App
# aktualisiert jeweils 15 Minuten später. Ein Lauf dauert etwa 10–11 Minuten (678 Symbole).
#
# Ein Befehl, ohne Rückfragen, idempotent:
#   GITHUB_TOKEN="..." /workspace/roja-daten/run_daily.sh
#
# Jeder Lauf holt frisch bei Yahoo ab (--cache-hours 0), damit nie der Stand
# des Vorlaufs ausgeliefert wird. Der Rohdaten-Cache (cache/) wird trotzdem
# bei jedem Abruf fortgeschrieben und dient als Abbruch-Reserve:
#   GITHUB_TOKEN="..." /workspace/roja-daten/run_daily.sh --resume
# setzt einen abgebrochenen Lauf mit den bereits geholten Daten fort
# (Cache-Einträge bis 10 h alt werden übernommen, ältere neu geholt).
#
# Der Token wird nur aus der Umgebung gelesen und nirgends geschrieben.
# Ergebnis: Branch `daten` (nur marketdata.bin, AES-256-GCM verschlüsselt,
# ein Commit je Lauf), Doku/Skripte auf `main`. Protokoll: run.log.
# Schlüssel: secret/marketdata.key (bleibt lokal, nie im Repo/Log).
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${GITHUB_TOKEN:-}" ]; then
  echo "FEHLER: GITHUB_TOKEN ist nicht gesetzt." >&2
  exit 2
fi

# Abbruch-Reserve: --resume nutzt den Cache des abgebrochenen Laufs (10 h gültig).
CACHE_HOURS="${CACHE_HOURS:-0}"
if [ "${1:-}" = "--resume" ]; then
  shift
  CACHE_HOURS="${CACHE_HOURS_OVERRIDE:-10}"
fi

# Kein paralleler Zweitlauf (falls ein Lauf wegen Drosselung noch läuft).
if command -v flock >/dev/null 2>&1; then
  exec 9>"$PWD/.run.lock"
  if ! flock -n 9; then
    echo "FEHLER: Es läuft bereits ein Marktdaten-Lauf (.run.lock)." >&2
    exit 3
  fi
fi

echo "=== $(date -u '+%Y-%m-%d %H:%M:%S UTC') Marktdaten-Lauf (Cache ${CACHE_HOURS} h) ===" | tee -a run.log
python3 marketdata.py --full-rule all --cache-hours "$CACHE_HOURS" "$@" 2>&1 | tee -a run.log
# Prüfung vor dem Upload: bei Problemen Abbruch (kein Klartext- oder Binär-Upload).
if ! python3 validate.py marketdata.json 2>&1 | tee -a run.log; then
  echo "FEHLER: validate.py hat Probleme gemeldet – kein Upload." | tee -a run.log
  exit 4
fi
echo "[$(date '+%H:%M:%S')] validate.py: OK" | tee -a run.log
python3 upload.py 2>&1 | tee -a run.log
