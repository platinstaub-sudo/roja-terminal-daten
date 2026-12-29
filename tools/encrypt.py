#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Roja-Terminal – Verschlüsselung der Marktdaten-Datei (AES-256-GCM)
(c) by Roja 2026

Dateiformat marketdata.bin (Branch `daten`):

  Bytes  0.. 4   Magic  "ROJA1" (5 Bytes ASCII)
  Bytes  5..16   Nonce (12 Bytes, je Lauf zufällig aus os.urandom)
  ab Byte 17     Ciphertext (Klartext = marketdata.json als UTF-8),
                 gefolgt vom 16-Byte-GCM-Tag (Standard-GCM, kein Base64)

  AAD = Magic "ROJA1" (wird beim Entschlüsseln mitgeprüft)

Schlüssel: 32 Bytes (256 Bit) als Hex (64 Zeichen, eine Zeile) in
secret/marketdata.key (Verzeichnis 700, Datei 600). Pfad überschreibbar mit
der Umgebungsvariable MARKTDATA_KEY_FILE. Der Schlüssel gehört nicht ins Repo,
nicht in Logs und nicht in die App-Quelle.

Aufruf:
  python3 encrypt.py encrypt [klar.json] [marketdata.bin]
  python3 encrypt.py decrypt [marketdata.bin] [klar.json]
"""
from __future__ import annotations

import os
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = os.path.dirname(os.path.abspath(__file__))
MAGIC = b"ROJA1"
MAGIC_LEN = len(MAGIC)
NONCE_LEN = 12
TAG_LEN = 16
KEY_BYTES = 32
DEFAULT_KEY_FILE = os.path.join(ROOT, "secret", "marketdata.key")


def key_path(explicit: str | None = None) -> str:
    return explicit or os.environ.get("MARKTDATA_KEY_FILE") or DEFAULT_KEY_FILE


def load_key(path: str | None = None) -> bytes:
    """Liest den 32-Byte-Schlüssel (Hex) aus der Schlüsseldatei."""
    p = key_path(path)
    with open(p, "r", encoding="ascii") as f:
        h = "".join(f.read().split())
    try:
        key = bytes.fromhex(h)
    except ValueError as e:
        raise ValueError(f"Schlüsseldatei {p}: kein Hex") from e
    if len(key) != KEY_BYTES:
        raise ValueError(f"Schlüsseldatei {p}: {len(key)} Bytes statt {KEY_BYTES}")
    return key


def encrypt_bytes(plain: bytes, key: bytes) -> bytes:
    """Magic + Nonce + Ciphertext + Tag. Klartext unverändert UTF-8/JSON."""
    if len(key) != KEY_BYTES:
        raise ValueError("Schlüssel muss 32 Bytes haben")
    nonce = os.urandom(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plain, MAGIC)
    return MAGIC + nonce + ct


def decrypt_bytes(blob: bytes, key: bytes) -> bytes:
    """Prüft Magic, AAD und Tag; wirft InvalidTag bei falschem Schlüssel/Manipulation."""
    if len(blob) < MAGIC_LEN + NONCE_LEN + TAG_LEN:
        raise ValueError("Datei zu kurz für ROJA1-Format")
    if blob[:MAGIC_LEN] != MAGIC:
        raise ValueError("Magic fehlt – keine ROJA1-Datei")
    nonce = blob[MAGIC_LEN:MAGIC_LEN + NONCE_LEN]
    ct = blob[MAGIC_LEN + NONCE_LEN:]
    return AESGCM(key).decrypt(nonce, ct, MAGIC)


def encrypt_file(src: str, dst: str, key: bytes | None = None) -> int:
    """Verschlüsselt src nach dst (atomar). Rückgabe: Größe von dst in Bytes."""
    if key is None:
        key = load_key()
    with open(src, "rb") as f:
        plain = f.read()
    blob = encrypt_bytes(plain, key)
    tmp = dst + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, dst)
    return len(blob)


def decrypt_file(src: str, dst: str, key: bytes | None = None) -> int:
    if key is None:
        key = load_key()
    with open(src, "rb") as f:
        blob = f.read()
    plain = decrypt_bytes(blob, key)
    tmp = dst + ".tmp"
    with open(tmp, "wb") as f:
        f.write(plain)
    os.replace(tmp, dst)
    return len(plain)


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in ("encrypt", "decrypt"):
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "encrypt":
        src = argv[2] if len(argv) > 2 else os.path.join(ROOT, "marketdata.json")
        dst = argv[3] if len(argv) > 3 else os.path.join(ROOT, "marketdata.bin")
        n = encrypt_file(src, dst)
        print(f"Verschlüsselt: {src} -> {dst} · {n} Bytes (Magic ROJA1 + 12 Nonce + Ciphertext + 16 Tag)")
    else:
        src = argv[2] if len(argv) > 2 else os.path.join(ROOT, "marketdata.bin")
        dst = argv[3] if len(argv) > 3 else os.path.join(ROOT, "marketdata.json")
        n = decrypt_file(src, dst)
        print(f"Entschlüsselt: {src} -> {dst} · {n} Bytes Klartext")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
