#!/usr/bin/env python3
"""mkferpkg.py — build a .ferpkg bundle for ferra-pkg (Phase C).

Usage: mkferpkg.py <name> <version> <out.ferpkg> <guest-path>=<host-file>[:mode:uid:gid]...

Format (see PHASE-C.md):
  FERPKG1\nname=<name>\nversion=<version>\n
  file=<path> <mode-octal> <uid> <gid> <size> <sha256hex>\n ...
  data\n<raw bytes concatenated in manifest order>
Checksum: SHA-256 chained over 1024-byte chunks
(h = SHA256(chunk0); h = SHA256(h || chunk_i)).
"""
import hashlib
import sys


def pkg_hash(data):
    if not data:
        return hashlib.sha256(b"").hexdigest()
    h = None
    for off in range(0, len(data), 1024):
        chunk = data[off:off + 1024]
        h = hashlib.sha256(chunk if h is None else h + chunk).digest()
    return h.hex()


def main():
    if len(sys.argv) < 5:
        print(__doc__)
        return 2
    name, version, out = sys.argv[1], sys.argv[2], sys.argv[3]
    lines = ["FERPKG1", f"name={name}", f"version={version}"]
    payload = b""
    for spec in sys.argv[4:]:
        guest, rest = spec.split("=", 1)
        parts = rest.rsplit(":", 3)
        mode, uid, gid, host = "644", "0", "0", rest
        if len(parts) == 4 and all(p.isdigit() for p in parts[1:]):
            host, mode, uid, gid = parts
        with open(host, "rb") as f:
            data = f.read()
        lines.append(f"file={guest} {mode} {uid} {gid} {len(data)} "
                     f"{pkg_hash(data)}")
        payload += data
    lines.append("data")
    with open(out, "wb") as f:
        f.write(("\n".join(lines) + "\n").encode())
        f.write(payload)
    print(f"mkferpkg: wrote {out} ({name} {version}, "
          f"{len(sys.argv) - 4} files, {len(payload)} payload bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
