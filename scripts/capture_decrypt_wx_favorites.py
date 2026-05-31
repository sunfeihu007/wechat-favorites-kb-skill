#!/usr/bin/env python3
"""Capture the WeChat favorite.db key with Frida and decrypt favorite.db."""

from __future__ import annotations

import argparse
import os
import sqlite3
import struct
import time
from pathlib import Path

from Crypto.Cipher import AES

PAGE_SZ = 4096
SALT_SZ = 16
RESERVE_SZ = 80
SQLITE_HDR = b"SQLite format 3\x00"
WAL_HEADER_SZ = 32
WAL_FRAME_HEADER_SZ = 24

JS_CODE = r"""
function buf2hex(buffer) {
    var a = new Uint8Array(buffer); var h = '';
    for (var i = 0; i < a.length; i++) h += ('0' + a[i].toString(16)).slice(-2);
    return h;
}
var found = false;
Process.enumerateModules().forEach(function(m) {
    if (found) return;
    m.enumerateExports().forEach(function(exp) {
        if (found) return;
        if (exp.name === "CCKeyDerivationPBKDF") {
            found = true;
            send("[*] Hook installed on " + m.name);
            Interceptor.attach(exp.address, {
                onEnter: function(args) {
                    this.pwLen = args[2].toInt32();
                    this.saltLen = args[4].toInt32();
                    this.rounds = args[6].toInt32();
                    this.pw = args[1]; this.salt = args[3];
                    this.dk = args[7]; this.dkLen = args[8].toInt32();
                },
                onLeave: function(retval) {
                    if (this.pwLen < 4 || this.pwLen > 256) return;
                    if (this.saltLen < 4 || this.saltLen > 64) return;
                    var saltHex = buf2hex(this.salt.readByteArray(this.saltLen));
                    var dkHex = buf2hex(this.dk.readByteArray(this.dkLen));
                    var pwHex = buf2hex(this.pw.readByteArray(this.pwLen));
                    send("[PBKDF2] r=" + this.rounds + " salt=" + saltHex + " dkLen=" + this.dkLen);
                    var f = new File("/tmp/wechat_frida_keys.log", "a");
                    f.write("rounds=" + this.rounds + "\n");
                    f.write("pw=" + pwHex + "\n");
                    f.write("salt=" + saltHex + "\n");
                    f.write("dk=" + dkHex + "\n\n");
                    f.flush(); f.close();
                }
            });
        }
    });
});
if (!found) send("[!] CCKeyDerivationPBKDF not found");
"""


def db_salt(db_path: Path) -> str:
    with db_path.open("rb") as f:
        return f.read(SALT_SZ).hex()


def parse_key_log(log_path: Path, wanted_salt: str) -> bytes | None:
    if not log_path.exists():
        return None

    matches: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            if current:
                matches.append(current)
                current = {}
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            current[key] = value
    if current:
        matches.append(current)

    candidates = []
    for row in matches:
        if row.get("salt", "").lower() != wanted_salt.lower():
            continue
        dk = row.get("dk", "")
        if len(dk) >= 64:
            candidates.append(row)

    if not candidates:
        return None

    preferred = [row for row in candidates if row.get("rounds") == "256000"]
    selected = (preferred or candidates)[-1]
    return bytes.fromhex(selected["dk"][:64])


def capture_key(wechat_exe: Path, seconds: int, log_path: Path) -> None:
    import frida

    if log_path.exists():
        backup = log_path.with_suffix(f".log.{int(time.time())}.bak")
        log_path.rename(backup)
        print(f"[INFO] Existing key log moved to {backup}")

    device = frida.get_local_device()
    pid = device.spawn([str(wechat_exe)])
    session = device.attach(pid)
    script = session.create_script(JS_CODE)

    def on_message(message, data):
        payload = message.get("payload") if isinstance(message, dict) else None
        print(payload or message)

    script.on("message", on_message)
    script.load()
    device.resume(pid)
    print("[ACTION] WeChat is running. Open Favorites in WeChat now.")
    print(f"[INFO] Capturing PBKDF2 calls for {seconds} seconds...")
    time.sleep(seconds)
    session.detach()
    print(f"[INFO] Capture finished. Log: {log_path}")


def decrypt_page(enc_key: bytes, page_data: bytes, pgno: int) -> bytes:
    iv = page_data[PAGE_SZ - RESERVE_SZ : PAGE_SZ - RESERVE_SZ + 16]
    if pgno == 1:
        encrypted = page_data[SALT_SZ : PAGE_SZ - RESERVE_SZ]
        decrypted = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(encrypted)
        return SQLITE_HDR + decrypted + b"\x00" * RESERVE_SZ

    encrypted = page_data[: PAGE_SZ - RESERVE_SZ]
    decrypted = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(encrypted)
    return decrypted + b"\x00" * RESERVE_SZ


def decrypt_db(db_path: Path, out_path: Path, enc_key: bytes) -> int:
    total_pages = db_path.stat().st_size // PAGE_SZ
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with db_path.open("rb") as fin, out_path.open("wb") as fout:
        for pgno in range(1, total_pages + 1):
            page = fin.read(PAGE_SZ)
            if len(page) < PAGE_SZ:
                page += b"\x00" * (PAGE_SZ - len(page))
            fout.write(decrypt_page(enc_key, page, pgno))
    return total_pages


def decrypt_wal(wal_path: Path, out_path: Path, enc_key: bytes) -> int:
    if not wal_path.exists() or wal_path.stat().st_size <= WAL_HEADER_SZ:
        return 0

    patched = 0
    with wal_path.open("rb") as wf, out_path.open("r+b") as df:
        wal_hdr = wf.read(WAL_HEADER_SZ)
        wal_salt1 = struct.unpack(">I", wal_hdr[16:20])[0]
        wal_salt2 = struct.unpack(">I", wal_hdr[20:24])[0]
        frame_size = WAL_FRAME_HEADER_SZ + PAGE_SZ

        while wf.tell() + frame_size <= wal_path.stat().st_size:
            fh = wf.read(WAL_FRAME_HEADER_SZ)
            if len(fh) < WAL_FRAME_HEADER_SZ:
                break
            pgno = struct.unpack(">I", fh[0:4])[0]
            frame_salt1 = struct.unpack(">I", fh[8:12])[0]
            frame_salt2 = struct.unpack(">I", fh[12:16])[0]
            ep = wf.read(PAGE_SZ)
            if len(ep) < PAGE_SZ:
                break
            if pgno == 0 or pgno > 1000000:
                continue
            if frame_salt1 != wal_salt1 or frame_salt2 != wal_salt2:
                continue
            df.seek((pgno - 1) * PAGE_SZ)
            df.write(decrypt_page(enc_key, ep, pgno))
            patched += 1
    return patched


def validate_sqlite(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    return [row[0] for row in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="Encrypted favorite.db path")
    parser.add_argument("--out", required=True, type=Path, help="Decrypted favorite.db output path")
    parser.add_argument("--wechat-exe", type=Path, default=Path.home() / "Desktop/WeChat.app/Contents/MacOS/WeChat")
    parser.add_argument("--seconds", type=int, default=150, help="Frida capture duration")
    parser.add_argument("--log", type=Path, default=Path("/tmp/wechat_frida_keys.log"))
    parser.add_argument("--skip-capture", action="store_true", help="Only parse an existing key log and decrypt")
    args = parser.parse_args()

    wanted_salt = db_salt(args.db)
    print(f"[INFO] favorite.db salt: {wanted_salt}")

    key = parse_key_log(args.log, wanted_salt)
    if key:
        print("[INFO] Found matching key in existing Frida log.")
    elif args.skip_capture:
        print(f"[ERROR] No key for salt {wanted_salt} in {args.log}")
        return 3
    else:
        if not args.wechat_exe.exists():
            print(f"[ERROR] WeChat executable not found: {args.wechat_exe}")
            return 2
        capture_key(args.wechat_exe, args.seconds, args.log)
        key = parse_key_log(args.log, wanted_salt)
        if not key:
            print(f"[ERROR] No key for salt {wanted_salt} captured.")
            print("[HINT] Re-run and make sure Favorites is opened while capture is running.")
            return 4

    pages = decrypt_db(args.db, args.out, key)
    wal_pages = decrypt_wal(Path(str(args.db) + "-wal"), args.out, key)
    tables = validate_sqlite(args.out)
    print(f"[OK] Decrypted {pages} pages, patched {wal_pages} WAL frames.")
    print(f"[OK] SQLite tables: {', '.join(tables[:10])}")
    print(f"[OK] Output: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
