#!/usr/bin/env python3
"""Host listener for the FerOS F7 slirp gate (Boot A).

Listens on 127.0.0.1:9000 (TCP) and 127.0.0.1:9001 (UDP) for the
guest's /bin/nettest client:
  - TCP: accepts, expects "HELLO-FEROS", replies "HOST-REPLY".
  - UDP: expects "PING-UDP!", replies "PONG-UDP!".
Runs for 60 seconds, then exits. Logs every exchange to stdout.

Note: on this host QEMU user networking (slirp) drops guest UDP
datagrams (see F7.md), so the UDP half is only exercised by the
socket peer (tests/host/hostpeer.py); this listener's UDP side exists
so the slirp gate degrades to a TCP-only check rather than a
listener error.
"""
import socket
import threading
import time

TCP_PORT = 9000
UDP_PORT = 9001
RUNTIME = 60


def tcp_server():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", TCP_PORT))
    s.listen(5)
    print("tcp listening", flush=True)
    while True:
        try:
            c, _ = s.accept()
        except OSError:
            return

        def handle(c=c):
            try:
                data = c.recv(1024)
                print("tcp got", data, flush=True)
                if data == b"HELLO-FEROS":
                    c.sendall(b"HOST-REPLY")
                else:
                    print("tcp WRONG DATA", flush=True)
            except Exception as e:
                print("tcp err", e, flush=True)
            finally:
                c.close()

        threading.Thread(target=handle, daemon=True).start()


def udp_server():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", UDP_PORT))
    print("udp listening", flush=True)
    while True:
        try:
            data, addr = s.recvfrom(1024)
        except OSError:
            return
        print("udp got", data, flush=True)
        if data == b"PING-UDP!":
            s.sendto(b"PONG-UDP!", addr)


threading.Thread(target=tcp_server, daemon=True).start()
threading.Thread(target=udp_server, daemon=True).start()
time.sleep(RUNTIME)
