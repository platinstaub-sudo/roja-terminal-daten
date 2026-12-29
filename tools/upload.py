#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Roja-Terminal – Upload der Marktdaten-Datei nach GitHub
(c) by Roja 2026

Ablage:
  * Branch `main`  : README.md, SCHEMA.md, tools/*  (Doku und Skripte, per Contents-API)
  * Branch `daten` : NUR marketdata.bin – bei jedem Lauf ein einzelner neuer
                     Commit ohne Eltern (Orphan) per Force-Push. Auf dem Branch
                     liegt also immer genau ein Stand (ein Baum, eine Datei);
                     die Datei wächst nicht als Commit-Historie mit.
  Raw-URL: https://raw.githubusercontent.com/<repo>/daten/marketdata.bin

marketdata.bin ist verschlüsselt (AES-256-GCM, Format siehe encrypt.py):
Magic "ROJA1" + 12 Bytes Nonce + Ciphertext + 16 Bytes Tag; Klartext ist
marketdata.json (UTF-8). Der Schlüssel kommt aus secret/marketdata.key
(oder $MARKTDATA_KEY_FILE) und wird nie hochgeladen, geloggt oder ausgegeben.
Ohne Schlüssel bricht der Upload ab, es wird nichts im Klartext hochgeladen.

Der Token kommt ausschließlich aus der Umgebungsvariable GITHUB_TOKEN und wird
nirgends gespeichert oder geloggt. Idempotent: gleiche Inhalte (gleicher
Git-Blob-SHA) werden nicht erneut hochgeladen.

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

import encrypt as md_crypto

ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = "platinstaub-sudo/roja-terminal-daten"
BRANCH = "main"          # Doku und Skripte
DATA_BRANCH = "daten"    # nur marketdata.bin (verschlüsselt), ein Commit (Orphan, Force-Push)
API = "https://api.github.com"

# Doku/Skripte auf main: (lokale Datei, Zielpfad im Repo)
MAIN_FILES = [
    ("SCHEMA.md", "SCHEMA.md"),
    ("README.md", "README.md"),
    ("marketdata.py", "tools/marketdata.py"),
    ("news.py", "tools/news.py"),
    ("upload.py", "tools/upload.py"),
    ("validate.py", "tools/validate.py"),
    ("encrypt.py", "tools/encrypt.py"),
    ("run_daily.sh", "tools/run_daily.sh"),
    ("regel_lauf.sh", "tools/regel_lauf.sh"),
]
# Datendatei auf dem Branch `daten`: verschlüsselt, Quelle ist das lokale JSON
DATA_FILE = ("marketdata.bin", "marketdata.bin")
PLAIN_FILE = "marketdata.json"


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

    # ---- Contents-API (main: Doku, Skripte) --------------------------------

    def remote_sha(self, path: str, branch: str):
        r = self.s.get(f"{API}/repos/{REPO}/contents/{path}", params={"ref": branch}, timeout=30)
        if r.status_code == 200:
            j = r.json()
            if isinstance(j, dict) and j.get("type") == "file":
                return j.get("sha")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return None

    def put_file(self, path: str, data: bytes, message: str, branch: str, tries: int = 4):
        """Rückgabe: ('created'|'updated'|'unchanged', sha)."""
        local_sha = git_blob_sha(data)
        for attempt in range(tries):
            sha = self.remote_sha(path, branch)
            if sha == local_sha:
                return "unchanged", sha
            payload = {
                "message": message,
                "content": base64.b64encode(data).decode("ascii"),
                "branch": branch,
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

    def delete_file(self, path: str, message: str, branch: str, tries: int = 3) -> str:
        """Löscht eine Datei auf einem Branch. Rückgabe: 'deleted' | 'absent'."""
        for attempt in range(tries):
            sha = self.remote_sha(path, branch)
            if not sha:
                return "absent"
            r = self.s.delete(f"{API}/repos/{REPO}/contents/{path}",
                              json={"message": message, "sha": sha, "branch": branch}, timeout=60)
            if r.status_code == 200:
                return "deleted"
            if r.status_code == 404:
                return "absent"
            if r.status_code in (409, 422, 500, 502, 503, 504):
                log(f"  {path}: HTTP {r.status_code} beim Löschen – neuer Versuch ({attempt + 1}/{tries})")
                time.sleep(3 + 4 * attempt)
                continue
            raise RuntimeError(f"GitHub Löschen {path}: HTTP {r.status_code} {r.text[:300]}")
        raise RuntimeError(f"GitHub Löschen {path}: aufgegeben nach {tries} Versuchen")

    # ---- Git-Data-API (Branch `daten`: ein Orphan-Commit, Force-Push) -------

    def branch_tip(self, branch: str):
        """Commit-SHA der Branch-Spitze oder None, wenn der Branch fehlt."""
        r = self.s.get(f"{API}/repos/{REPO}/git/ref/heads/{branch}", timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()["object"]["sha"]

    def blob_on_branch(self, branch: str, path: str):
        """Blob-SHA der Datei `path` in der Branch-Spitze (nur direkte Baum-Ebene)."""
        tip = self.branch_tip(branch)
        if not tip:
            return None
        r = self.s.get(f"{API}/repos/{REPO}/git/commits/{tip}", timeout=30)
        r.raise_for_status()
        tree_sha = r.json()["tree"]["sha"]
        r = self.s.get(f"{API}/repos/{REPO}/git/trees/{tree_sha}", timeout=30)
        r.raise_for_status()
        for e in r.json().get("tree", []):
            if e.get("path") == path and e.get("type") == "blob":
                return e.get("sha")
        return None

    def push_orphan(self, branch: str, path: str, data: bytes, message: str, tries: int = 4):
        """Schreibt genau eine Datei als einzigen Commit (ohne Eltern) auf `branch`.

        Der Baum wird ohne base_tree angelegt -> der Branch enthält danach nur
        diese eine Datei, und der vorherige Commit ist nicht mehr erreichbar.
        Rückgabe: ('created'|'updated'|'unchanged', blob_sha, commit_sha).
        """
        local_sha = git_blob_sha(data)
        for attempt in range(tries):
            try:
                current = self.blob_on_branch(branch, path)
                if current == local_sha:
                    return "unchanged", local_sha, self.branch_tip(branch)
                r = self.s.post(f"{API}/repos/{REPO}/git/blobs",
                                json={"content": base64.b64encode(data).decode("ascii"),
                                      "encoding": "base64"}, timeout=120)
                r.raise_for_status()
                blob_sha = r.json()["sha"]
                r = self.s.post(f"{API}/repos/{REPO}/git/trees",
                                json={"tree": [{"path": path, "mode": "100644",
                                                "type": "blob", "sha": blob_sha}]}, timeout=60)
                r.raise_for_status()
                tree_sha = r.json()["sha"]
                r = self.s.post(f"{API}/repos/{REPO}/git/commits",
                                json={"message": message, "tree": tree_sha, "parents": []}, timeout=60)
                r.raise_for_status()
                commit_sha = r.json()["sha"]
                if current is None and self.branch_tip(branch) is None:
                    r = self.s.post(f"{API}/repos/{REPO}/git/refs",
                                    json={"ref": f"refs/heads/{branch}", "sha": commit_sha}, timeout=60)
                else:
                    r = self.s.patch(f"{API}/repos/{REPO}/git/refs/heads/{branch}",
                                     json={"sha": commit_sha, "force": True}, timeout=60)
                if r.status_code in (200, 201):
                    return ("updated" if current else "created"), blob_sha, commit_sha
                if r.status_code in (409, 422, 500, 502, 503, 504):
                    log(f"  {branch}: HTTP {r.status_code} – neuer Versuch ({attempt + 1}/{tries})")
                    time.sleep(3 + 4 * attempt)
                    continue
                raise RuntimeError(f"GitHub Ref {branch}: HTTP {r.status_code} {r.text[:300]}")
            except requests.RequestException as e:
                log(f"  {branch}: Netzwerkfehler {e} – neuer Versuch ({attempt + 1}/{tries})")
                time.sleep(3 + 4 * attempt)
        raise RuntimeError(f"GitHub Orphan-Push {branch}: aufgegeben nach {tries} Versuchen")


def main() -> int:
    global REPO, BRANCH
    ap = argparse.ArgumentParser(description="Marktdaten nach GitHub hochladen")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--branch", default=BRANCH, help="Branch für Doku/Skripte (Standard main)")
    ap.add_argument("--data-branch", default=DATA_BRANCH,
                    help="Branch für marketdata.json (Standard daten, Orphan-Force-Push)")
    ap.add_argument("--only", nargs="*", help="nur diese Dateien (Name oder Zielpfad)")
    ap.add_argument("--message", default=None)
    args = ap.parse_args()

    REPO, BRANCH = args.repo, args.branch
    raw = f"https://raw.githubusercontent.com/{REPO}/{args.data_branch}/{DATA_FILE[1]}"

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("FEHLER: Umgebungsvariable GITHUB_TOKEN fehlt.", file=sys.stderr)
        return 2

    only = set(args.only) if args.only else None
    files = [f for f in MAIN_FILES if only is None or f[0] in only or f[1] in only]
    do_data = only is None or DATA_FILE[0] in only or DATA_FILE[1] in only
    if only and not files and not do_data:
        print(f"FEHLER: --only passt zu keiner Datei: {args.only}", file=sys.stderr)
        return 2

    gh = GitHub(token)
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    summary = None
    try:
        with open(os.path.join(ROOT, "last_run.json"), "r", encoding="utf-8") as f:
            lr = json.load(f)
        c = lr.get("counts") or {}
        summary = (f"{c.get('symbols')} Symbole, Historie {c.get('withHistory')}, "
                   f"Kursziel {c.get('withTarget')}, Stand {lr.get('finishedAt')}")
    except Exception:  # noqa: BLE001
        pass
    message = args.message or (f"Marktdaten {stamp}" + (f" – {summary}" if summary else ""))

    ok = True

    # 1) Doku und Skripte auf main (nur geänderte Dateien)
    for local, target in files:
        src = os.path.join(ROOT, local)
        if not os.path.exists(src):
            log(f"  {local}: fehlt lokal – übersprungen")
            continue
        with open(src, "rb") as f:
            data = f.read()
        try:
            action, sha = gh.put_file(target, data, message, BRANCH)
        except Exception as e:  # noqa: BLE001
            log(f"  {target}: FEHLER {e}")
            ok = False
            continue
        log(f"  {target} ({BRANCH}): {action} ({len(data) / 1024:.0f} KB, sha {str(sha)[:10]})")

    # 2) Datendatei verschlüsseln und als einzelner Orphan-Commit auf `daten`
    if do_data:
        local, target = DATA_FILE
        src = os.path.join(ROOT, local)
        try:
            size_bin = md_crypto.encrypt_file(os.path.join(ROOT, PLAIN_FILE), src)
            log(f"  {local}: verschlüsselt (AES-256-GCM, ROJA1) · {size_bin / 1024 / 1024:.2f} MB "
                f"({size_bin} Bytes) aus {PLAIN_FILE}")
        except Exception as e:  # noqa: BLE001
            log(f"  {local}: FEHLER bei der Verschlüsselung – nichts hochgeladen: {e}")
            return 1
        with open(src, "rb") as f:
            data = f.read()
        try:
            action, blob_sha, commit_sha = gh.push_orphan(args.data_branch, target, data, message)
            log(f"  {target} ({args.data_branch}): {action} · {len(data) / 1024 / 1024:.2f} MB "
                f"({len(data)} Bytes) · blob {str(blob_sha)[:10]} · commit {str(commit_sha)[:10]}")
            if action != "unchanged":
                # Der Branch enthält nur diesen einen Commit; alte Stände sind nicht mehr erreichbar.
                log(f"  {args.data_branch}: Force-Push als Orphan-Commit (1 Datei, 1 Commit)")
        except Exception as e:  # noqa: BLE001
            log(f"  {target} ({args.data_branch}): FEHLER {e}")
            ok = False

    if ok:
        log(f"Fertig. URL: {raw}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
