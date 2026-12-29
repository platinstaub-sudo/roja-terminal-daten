#!/usr/bin/env bash
# Roja-Terminal – Regel-Lauf des Datenagenten
# (c) Roja 2026
#
# Ein vollständiger Lauf ohne Rückfragen:
#   GITHUB_TOKEN="..." /workspace/roja-daten/regel_lauf.sh
# ruft run_daily.sh auf (frischer Abruf, validate.py, Verschlüsselung, Upload),
# prüft danach den Stand auf Branch `daten` gegen die lokale Datei und schreibt
# das Ergebnis nach laeufe/letzter_lauf.json (und eine Kopie je Lauf).
# Der Token bleibt in der Umgebung, wird nirgends geschrieben oder geloggt.
set -uo pipefail
cd "$(dirname "$0")"
BASE="$PWD"
mkdir -p "$BASE/laeufe"
STAMP="$(date '+%Y%m%d_%H%M%S')"
LOG="$BASE/laeufe/lauf_$STAMP.log"
STARTED="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
START_EPOCH="$(date +%s)"
STATUS_TMP="$BASE/laeufe/.status_$STAMP.json"

write_status() {
  # $1=exitcode $2=phase $3=hinweis
  python3 - "$STATUS_TMP" "$STARTED" "$1" "$2" "$3" "$(( $(date +%s) - START_EPOCH ))" "$LOG" <<'PY'
import json, sys
out, started, rc, phase, note, dur, log = sys.argv[1:8]
d = {"startedAt": started, "finishedAt": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()),
     "exitCode": int(rc), "phase": phase, "note": note, "durationSec": int(dur), "log": log}
json.dump(d, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
  mv -f "$STATUS_TMP" "$BASE/laeufe/letzter_lauf.json"
}

if [ -z "${GITHUB_TOKEN:-}" ]; then
  echo "FEHLER: GITHUB_TOKEN ist nicht gesetzt." > "$LOG"
  write_status 2 "start" "GITHUB_TOKEN fehlt in der Umgebung – kein Lauf gestartet"
  exit 2
fi

echo "=== $STARTED Regel-Lauf (Berlin $(date '+%Y-%m-%d %H:%M:%S %Z')) ===" > "$LOG"
./run_daily.sh "$@" < /dev/null >> "$LOG" 2>&1
RC=$?
echo "--- run_daily.sh Exit $RC nach $(( $(date +%s) - START_EPOCH )) s ---" >> "$LOG"

if [ "$RC" -ne 0 ]; then
  NOTE="$(grep -E 'FEHLER|Traceback|Error' "$LOG" | tail -3 | tr '\n' ' ' | cut -c1-300)"
  [ -z "$NOTE" ] && NOTE="run_daily.sh endete mit Exit $RC"
  write_status "$RC" "run_daily" "$NOTE"
  exit "$RC"
fi

# Gegenprobe: Branch `daten` gegen die lokale Datei (Bytegleichheit, Entschlüsselung, Commit).
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
RAW="https://raw.githubusercontent.com/platinstaub-sudo/roja-terminal-daten/daten/marketdata.bin"
curl -fsS --max-time 60 -o "$TMP/remote.bin" "$RAW" || { write_status 5 "verify" "Raw-URL nicht abrufbar"; exit 5; }
SAME=0; cmp -s "$BASE/marketdata.bin" "$TMP/remote.bin" && SAME=1
DEC_OK=0
if python3 "$BASE/encrypt.py" decrypt "$TMP/remote.bin" "$TMP/remote.json" >> "$LOG" 2>&1; then
  DEC_OK=1
fi
python3 - "$STATUS_TMP" "$STARTED" "$SAME" "$DEC_OK" "$TMP/remote.json" "$LOG" "$(( $(date +%s) - START_EPOCH ))" <<'PY'
import json, os, sys, time
out, started, same, dec_ok, remote_json, log, dur = sys.argv[1:8]
note = []
local = json.load(open("marketdata.json", encoding="utf-8"))
res = {"startedAt": started, "finishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
       "exitCode": 0, "phase": "ok", "note": "", "durationSec": int(dur), "log": log,
       "remoteByteGleich": same == "1", "entschluesselt": dec_ok == "1",
       "generatedAt": local.get("generatedAt"), "generatedAtEpoch": local.get("generatedAtEpoch"),
       "symbole": len(local.get("symbols", {}))}
if dec_ok == "1":
    try:
        r = json.load(open(remote_json, encoding="utf-8"))
        res["remoteGeneratedAt"] = r.get("generatedAt")
        res["remoteSymbole"] = len(r.get("symbols", {}))
        res["inhaltGleich"] = json.dumps(r, sort_keys=True) == json.dumps(local, sort_keys=True)
    except Exception as e:  # noqa: BLE001
        res["inhaltGleich"] = False
        res["phase"] = "verify"
        res["note"] = f"entschlüsselte Datei nicht lesbar: {e}"
else:
    res["phase"] = "verify"
    res["note"] = "Remote-Datei ließ sich nicht entschlüsseln"
if res["phase"] == "ok" and not (res.get("remoteByteGleich") and res.get("inhaltGleich")):
    res["phase"] = "verify"
    res["note"] = "Remote-Stand weicht von der lokalen Datei ab"
if res["phase"] != "ok":
    res["exitCode"] = 5
json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
mv -f "$STATUS_TMP" "$BASE/laeufe/letzter_lauf.json"
cp -f "$BASE/laeufe/letzter_lauf.json" "$BASE/laeufe/status_$STAMP.json"
PHASE="$(python3 -c 'import json;print(json.load(open("laeufe/letzter_lauf.json"))["phase"])' 2>/dev/null || echo verify)"
[ "$PHASE" = "ok" ] && exit 0 || exit 5
