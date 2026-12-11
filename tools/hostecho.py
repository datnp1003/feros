#!/usr/bin/env python3
"""Host TCP client for the FerOS F7 slirp hostfwd gate.

Connects to 127.0.0.1:9100 (forwarded by QEMU user networking to
the guest's 10.0.2.15:9100, where /bin/netlisten is listening),
sends "HOST-HELLO", and verifies the byte-identical echo.
Retries the whole exchange until it succeeds or 40 s elapse:
QEMU user networking accepts the host side of a forwarded
connection at once (it proxies the handshake) while the guest
side only completes once the guest's listen socket is up, so a
single short attempt would time out before the shell has even
started netlisten.
Exit 0 and prints "HOST ECHO OK" on success, exit 1 otherwise.
"""
import socket
import sys
import time

HOST = "127.0.0.1"
PORT = 9100
PAYLOAD = b"HOST-HELLO"
DEADLINE = 40


def attempt():
    """One connect/send/recv round. Returns the echoed bytes, or
    None when the exchange did not complete."""
    try:
        s = socket.create_connection((HOST, PORT), timeout=2)
    except OSError:
        return None
    try:
        s.settimeout(5)
        s.sendall(PAYLOAD)
        data = b""
        while len(data) < len(PAYLOAD):
            chunk = s.recv(1024)
            if not chunk:
                return None
            data += chunk
        return data
    except (OSError, socket.timeout):
        return None
    finally:
        s.close()


def main():
    deadline = time.time() + DEADLINE
    while time.time() < deadline:
        data = attempt()
        if data == PAYLOAD:
            print("HOST ECHO OK", flush=True)
            return 0
        if data is not None:
            print(f"HOST ECHO FAIL: got {data!r}", flush=True)
            return 1
        time.sleep(0.5)
    print("HOST ECHO FAIL: no echo within 40 s", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
