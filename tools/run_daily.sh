#!/usr/bin/env bash
# Roja-Terminal – täglicher Marktdaten-Lauf (Abruf + Bau + Upload)
# (c) by Roja 2026
#
# Ein Befehl, ohne Rückfragen, idempotent:
#   GITHUB_TOKEN="..." /workspace/roja-daten/run_daily.sh
#
# Der Token wird nur aus der Umgebung gelesen und nirgends geschrieben.
# Abbruch mittendrin ist unkritisch: der Rohdaten-Cache (cache/, 10 h gültig)
# lässt den nächsten Lauf dort weitermachen, wo der letzte aufgehört hat.
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${GITHUB_TOKEN:-}" ]; then
  echo "FEHLER: GITHUB_TOKEN ist nicht gesetzt." >&2
  exit 2
fi

echo "=== $(date -u '+%Y-%m-%d %H:%M:%S UTC') Marktdaten-Lauf ==="
python3 marketdata.py --full-rule all "$@"
python3 upload.py
