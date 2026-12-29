#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Roja-Terminal – Upload der Marktdaten-Datei nach GitHub
(c) by Roja 2026

Lädt marketdata.json (und optional SCHEMA.md, README.md, Skripte) in das
öffentliche Repository platinstaub-sudo/roja-terminal-daten (Branch main)
über die GitHub Contents-API. Der Token kommt ausschließlich aus der
Umgebungsvariable GITHUB_TOKEN und wird nirgends gespeichert oder geloggt.

Idempotent: Dateien, deren Git-Blob-SHA lokal und remote gleich ist, werden
nicht erneut hochgeladen (kein leerer Commit). Bei 409/5xx wird der SHA neu
geholt und der Upload wiederholt.

Beispiel:
  GITHUB_TOKEN="..." python3 upload.py
  GITHUB_TOKEN="..." python3 upload.py --only marketdata.json
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = "platinstaub-sudo/roja-terminal-daten"
BRANCH = "main"
API = "https://api.github.com"
RAW = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}"

# Standard-Uploadliste: (lokale Datei, Zielpfad im Repo)
DEFAULT_FILES = [
    ("marketdata.json", "marketdata.json"),
    ("SCHEMA.md", "SCHEMA.md"),
    ("README.md", "README.md"),
    ("marketdata.py", "tools/marketdata.py"),
    ("upload.py", "tools/upload.py"),
    ("validate.py", "tools/validate.py"),
    ("run_daily.sh", "tools/run_daily.sh"),
]


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHub:
    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "roja-terminal-daten-upload",
        })

    def remote_sha(self, path: str):
        r = self.s.get(f"{API}/repos/{REPO}/contents/{path}", params={"ref": BRANCH}, timeout=30)
        if r.status_code == 200:
            j = r.json()
            if isinstance(j, dict) and j.get("type") == "file":
                return j.get("sha")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return None

    def put_file(self, path: str, data: bytes, message: str, tries: int = 4):
        """Rückgabe: ('created'|'updated'|'unchanged', sha)."""
        local_sha = git_blob_sha(data)
        for attempt in range(tries):
            sha = self.remote_sha(path)
            if sha == local_sha:
                return "unchanged", sha
            payload = {
                "message": message,
                "content": base64.b64encode(data).decode("ascii"),
                "branch": BRANCH,
            }
            if sha:
                payload["sha"] = sha
            r = self.s.put(f"{API}/repos/{REPO}/contents/{path}", json=payload, timeout=120)
            if r.status_code in (200, 201):
                j = r.json()
                return ("updated" if sha else "created"), j.get("content", {}).get("sha")
            if r.status_code in (409, 422, 500, 502, 503, 504):
                log(f"  {path}: HTTP {r.status_code} – neuer Versuch ({attempt + 1}/{tries})")
                time.sleep(3 + 4 * attempt)
                continue
            raise RuntimeError(f"GitHub Upload {path}: HTTP {r.status_code} {r.text[:300]}")
        raise RuntimeError(f"GitHub Upload {path}: aufgegeben nach {tries} Versuchen")


def main() -> int:
    global REPO, BRANCH
    ap = argparse.ArgumentParser(description="Marktdaten nach GitHub hochladen")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--branch", default=BRANCH)
    ap.add_argument("--only", nargs="*", help="nur diese Dateien (Name oder Zielpfad)")
    ap.add_argument("--message", default=None)
    args = ap.parse_args()

    REPO, BRANCH = args.repo, args.branch

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("FEHLER: Umgebungsvariable GITHUB_TOKEN fehlt.", file=sys.stderr)
        return 2

    files = DEFAULT_FILES
    if args.only:
        files = [f for f in DEFAULT_FILES if f[0] in args.only or f[1] in args.only]
        if not files:
            print(f"FEHLER: --only passt zu keiner Datei: {args.only}", file=sys.stderr)
            return 2

    gh = GitHub(token)
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    summary = None
    counts = None
    try:
        with open(os.path.join(ROOT, "last_run.json"), "r", encoding="utf-8") as f:
            lr = json.load(f)
        counts = lr.get("counts")
        summary = (f"{counts.get('symbols')} Symbole, Historie {counts.get('withHistory')}, "
                   f"Kursziel {counts.get('withTarget')}, Stand {lr.get('finishedAt')}")
    except Exception:  # noqa: BLE001
        pass
    message = args.message or (f"Marktdaten {stamp}" + (f" – {summary}" if summary else ""))

    ok = True
    for local, target in files:
        src = os.path.join(ROOT, local)
        if not os.path.exists(src):
            log(f"  {local}: fehlt lokal – übersprungen")
            continue
        with open(src, "rb") as f:
            data = f.read()
        try:
            action, sha = gh.put_file(target, data, message)
        except Exception as e:  # noqa: BLE001
            log(f"  {target}: FEHLER {e}")
            ok = False
            continue
        log(f"  {target}: {action} ({len(data) / 1024:.0f} KB, sha {str(sha)[:10]})")

    if ok:
        log(f"Fertig. URL: {RAW}/marketdata.json")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
