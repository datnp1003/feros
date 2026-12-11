#!/usr/bin/env python3
"""Host peer for FerOS F7 socket-network testing (QEMU socket netdev).

Listens on 127.0.0.1:12345 for QEMU's socket netdev connection
(frames are 4-byte big-endian length + Ethernet frame) and acts as
the host 10.0.2.2 (MAC 52:54:00:12:34:57):
  - answers ARP requests for 10.0.2.2
  - answers ICMP echo requests to 10.0.2.2
  - TCP server on 9000: accepts, replies "HOST-REPLY" to "HELLO-FEROS"
  - UDP server on 9001: replies "PONG-UDP!" to "PING-UDP!"
  - logs every received frame (hex) to the log file
  - with --hostinit, sends host-initiated ARP/ICMP/TCP probes at
    the guest 10.0.2.15 after --delay seconds: an ARP request (the
    guest must answer), an ICMP echo request (the guest must reply),
    and a TCP connect to the guest's listen port 9100 (retried until
    the guest's netlisten is up), sending "HOST-HELLO" and verifying
    the byte-identical echo.

Usage: hostpeer.py [--log FILE] [--hostinit] [--delay SECS]
"""
import argparse
import socket
import struct
import sys
import threading
import time

HOST_IP = bytes([10, 0, 2, 2])
GUEST_IP = bytes([10, 0, 2, 15])
HOST_MAC = bytes([0x52, 0x54, 0x00, 0x12, 0x34, 0x57])
GUEST_MAC = bytes([0x52, 0x54, 0x00, 0x12, 0x34, 0x56])
BROADCAST = bytes([0xFF] * 6)

LOG = None


def log(msg):
    line = f"[{time.time():.3f}] {msg}"
    print(line, flush=True)
    if LOG:
        LOG.write(line + "\n")
        LOG.flush()


def csum(data):
    if len(data) % 2:
        data += b"\x00"
    s = 0
    for i in range(0, len(data), 2):
        s += (data[i] << 8) + data[i + 1]
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF


def eth_frame(dst_mac, src_mac, ethertype, payload):
    return dst_mac + src_mac + struct.pack(">H", ethertype) + payload


def ip_packet(src_ip, dst_ip, proto, payload, ip_id=1):
    total = 20 + len(payload)
    hdr = struct.pack(">BBHHHBBH4s4s", 0x45, 0, total, ip_id, 0x4000, 64,
                      proto, 0, src_ip, dst_ip)
    hdr = hdr[:10] + struct.pack(">H", csum(hdr)) + hdr[12:]
    return hdr + payload


def tcp_segment(src_port, dst_port, seq, ack, flags, payload=b"", window=8192):
    hdr = struct.pack(">HHIIBBHHH", src_port, dst_port, seq, ack,
                      5 << 4, flags, window, 0, 0)
    pseudo = HOST_IP + GUEST_IP + struct.pack(">BBH", 0, 6, len(hdr) + len(payload))
    seg = hdr + payload
    chk = csum(pseudo + seg)
    hdr = hdr[:16] + struct.pack(">H", chk) + hdr[18:]
    return hdr + payload


def udp_datagram(src_port, dst_port, payload):
    length = 8 + len(payload)
    hdr = struct.pack(">HHHH", src_port, dst_port, length, 0)
    pseudo = HOST_IP + GUEST_IP + struct.pack(">BBH", 0, 17, length)
    seg = hdr + payload
    chk = csum(pseudo + seg)
    if chk == 0:
        chk = 0xFFFF
    hdr = hdr[:6] + struct.pack(">H", chk) + hdr[8:]
    return hdr + payload


class Peer:
    def __init__(self, conn):
        self.conn = conn
        self.buf = b""
        self.tcp_state = "CLOSED"  # CLOSED, SYN_RCVD, ESTABLISHED
        self.tcp_seq = 1000
        self.tcp_guest_seq = 0
        self.tcp_guest_port = 0
        self.tcp_acked = False
        self.lock = threading.Lock()
        self.ready_event = threading.Event()
        self.arp_reply_seen = False
        self.icmp_reply_seen = False
        self.hi_state = "CLOSED"  # host-initiated TCP client state
        self.hi_port = 0          # peer-side source port of the probe
        self.hi_seq = 5000
        self.hi_ack = 0
        self.hi_echo_ok = False

    def send_frame(self, frame):
        with self.lock:
            self.conn.sendall(struct.pack(">I", len(frame)) + frame)

    def recv_frames(self):
        while True:
            while len(self.buf) < 4:
                chunk = self.conn.recv(65536)
                if not chunk:
                    return
                self.buf += chunk
            (ln,) = struct.unpack(">I", self.buf[:4])
            if ln < 14 or ln > 9000:
                log(f"BAD LENGTH {ln} — resync lost")
                return
            while len(self.buf) < 4 + ln:
                chunk = self.conn.recv(65536)
                if not chunk:
                    return
                self.buf += chunk
            frame = self.buf[4:4 + ln]
            self.buf = self.buf[4 + ln:]
            self.handle_frame(frame)

    def handle_frame(self, frame):
        log(f"RX eth len={len(frame)} dst={frame[:6].hex()} src={frame[6:12].hex()} "
            f"type=0x{struct.unpack('>H', frame[12:14])[0]:04x} hex={frame.hex()}")
        if len(frame) < 14:
            return
        etype = struct.unpack(">H", frame[12:14])[0]
        payload = frame[14:]
        if etype == 0x0806:
            self.handle_arp(frame, payload)
        elif etype == 0x0800:
            self.handle_ip(frame, payload)

    def handle_arp(self, frame, arp):
        if len(arp) < 28:
            return
        htype, ptype, hlen, plen, op = struct.unpack(">HHBBH", arp[:8])
        sender_mac, sender_ip = arp[8:14], arp[14:18]
        target_mac, target_ip = arp[18:24], arp[24:28]
        log(f"ARP op={op} sender={sender_ip.hex()}/{sender_mac.hex()} "
            f"target={target_ip.hex()}")
        if op == 2 and sender_ip == GUEST_IP:
            self.arp_reply_seen = True
            log("ARP REPLY RECEIVED from guest")
        if op == 1 and target_ip == HOST_IP:
            reply = struct.pack(">HHBBH", 1, 0x0800, 6, 4, 2) + HOST_MAC + \
                HOST_IP + sender_mac + sender_ip
            self.send_frame(eth_frame(sender_mac, HOST_MAC, 0x0806, reply))
            log("ARP reply sent")

    def handle_ip(self, frame, ip):
        if len(ip) < 20:
            return
        ihl = (ip[0] & 0xF) * 4
        proto = ip[9]
        src_ip, dst_ip = ip[12:16], ip[16:20]
        log(f"IP proto={proto} src={src_ip.hex()} dst={dst_ip.hex()} len={len(ip)}")
        if dst_ip != HOST_IP:
            return
        if proto == 1:
            self.handle_icmp(frame, ip, ihl)
        elif proto == 6:
            self.handle_tcp(frame, ip, ihl)
        elif proto == 17:
            self.handle_udp(frame, ip, ihl)

    def handle_icmp(self, frame, ip, ihl):
        icmp = ip[ihl:]
        if len(icmp) < 8:
            return
        if icmp[0] == 0:
            self.icmp_reply_seen = True
            log(f"ICMP ECHO REPLY RECEIVED id={struct.unpack('>H', icmp[4:6])[0]} "
                f"seq={struct.unpack('>H', icmp[6:8])[0]}")
            return
        if icmp[0] != 8:
            return
        log(f"ICMP echo request id={struct.unpack('>H', icmp[4:6])[0]} "
            f"seq={struct.unpack('>H', icmp[6:8])[0]}")
        reply_icmp = bytes([0, 0]) + icmp[2:4] + icmp[4:]
        reply_icmp = reply_icmp[:2] + struct.pack(">H", csum(reply_icmp)) + \
            reply_icmp[4:]
        pkt = ip_packet(HOST_IP, ip[12:16], 1, reply_icmp)
        self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
        log("ICMP echo reply sent")

    def handle_udp(self, frame, ip, ihl):
        udp = ip[ihl:]
        if len(udp) < 8:
            return
        sport, dport, length, chk = struct.unpack(">HHHH", udp[:8])
        data = udp[8:length]
        log(f"UDP {sport}->{dport} len={len(data)} csum=0x{chk:04x} data={data!r}")
        # Verify the guest's UDP checksum.
        pseudo = ip[12:16] + ip[16:20] + struct.pack(">BBH", 0, 17, length)
        calc = csum(pseudo + udp[:6] + b"\x00\x00" + udp[8:length])
        log(f"UDP checksum: guest=0x{chk:04x} recomputed=0x{calc:04x} "
            f"{'OK' if calc == chk else 'MISMATCH'}")
        if dport == 9999:
            self.ready_event.set()
            return
        if dport == 9001 and data == b"PING-UDP!":
            reply = udp_datagram(9001, sport, b"PONG-UDP!")
            pkt = ip_packet(HOST_IP, ip[12:16], 17, reply)
            self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
            log("UDP PONG-UDP! sent")

    def handle_tcp(self, frame, ip, ihl):
        tcp = ip[ihl:]
        if len(tcp) < 20:
            return
        sport, dport, seq, ack, off_flags = struct.unpack(">HHIIH", tcp[:14])
        flags = off_flags & 0x3F
        data = tcp[(off_flags >> 12) * 4:]
        flagstr = "".join(n for bit, n in
                          ((0x01, "F"), (0x02, "S"), (0x04, "R"),
                           (0x08, "P"), (0x10, "A")) if flags & bit)
        log(f"TCP {sport}->{dport} seq={seq} ack={ack} flags={flagstr} "
            f"data={data!r}")
        if dport != 9000:
            if sport == 9100 and dport == self.hi_port and self.hi_port != 0:
                self.handle_tcp_client(frame, ip, flags, seq, ack, data)
            return
        if flags & 0x04:  # RST
            self.tcp_state = "CLOSED"
            return
        if self.tcp_state == "CLOSED" and flags & 0x02:  # SYN
            self.tcp_guest_seq = seq + 1
            self.tcp_guest_port = sport
            seg = tcp_segment(9000, sport, self.tcp_seq, self.tcp_guest_seq,
                              0x12)  # SYN+ACK
            pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
            self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
            self.tcp_state = "SYN_RCVD"
            log("TCP SYN+ACK sent")
            return
        if self.tcp_state == "SYN_RCVD" and flags & 0x10:  # ACK
            self.tcp_state = "ESTABLISHED"
            self.tcp_seq += 1
            log("TCP ESTABLISHED")
            if data:
                self.tcp_data(frame, ip, seq, data)
            return
        if self.tcp_state == "ESTABLISHED":
            if data:
                self.tcp_data(frame, ip, seq, data)
            if flags & 0x01:  # FIN
                seg = tcp_segment(9000, sport, self.tcp_seq, seq + 1, 0x11)
                pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
                self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
                log("TCP FIN+ACK sent")
                self.tcp_state = "CLOSED"

    def handle_tcp_client(self, frame, ip, flags, seq, ack, data):
        if flags & 0x04:  # RST: probe failed, retry with a new port
            self.hi_state = "CLOSED"
            log("HI TCP RST received")
            return
        if self.hi_state == "SYN_SENT" and flags & 0x12 == 0x12:
            self.hi_ack = seq + 1
            seg = tcp_segment(self.hi_port, 9100, self.hi_seq, self.hi_ack, 0x10)
            pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
            self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
            self.hi_state = "ESTABLISHED"
            log("HI TCP ESTABLISHED (ACK sent)")
            # The SYN consumed one sequence number, so the data
            # starts at hi_seq + 1 (sending it at hi_seq makes
            # the guest drop it as out of sequence).
            self.hi_seq += 1
            seg = tcp_segment(self.hi_port, 9100, self.hi_seq, self.hi_ack,
                              0x18, b"HOST-HELLO")
            pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
            self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
            self.hi_seq += len(b"HOST-HELLO")
            log("HI TCP HOST-HELLO sent")
            return
        if self.hi_state == "ESTABLISHED":
            if data:
                if data == b"HOST-HELLO":
                    self.hi_echo_ok = True
                    log("HOST-INIT ECHO OK")
                else:
                    log(f"HI TCP wrong echo data={data!r}")
                seg = tcp_segment(self.hi_port, 9100, self.hi_seq,
                                  seq + len(data), 0x10)
                pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
                self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
                seg = tcp_segment(self.hi_port, 9100, self.hi_seq,
                                  seq + len(data), 0x11)
                pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
                self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
                log("HI TCP FIN+ACK sent")
                self.hi_state = "CLOSED"
                return
            if flags & 0x01:  # FIN from the guest
                seg = tcp_segment(self.hi_port, 9100, self.hi_seq, seq + 1, 0x10)
                pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
                self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
                log("HI TCP ACK for guest FIN sent")

    def tcp_data(self, frame, ip, seq, data):
        self.tcp_guest_seq = seq + len(data)
        if data == b"HELLO-FEROS":
            seg = tcp_segment(9000, self.tcp_guest_port, self.tcp_seq,
                              self.tcp_guest_seq, 0x18, b"HOST-REPLY")
            pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
            self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
            self.tcp_seq += len(b"HOST-REPLY")
            log("TCP HOST-REPLY sent")
        else:
            seg = tcp_segment(9000, self.tcp_guest_port, self.tcp_seq,
                              self.tcp_guest_seq, 0x10)
            pkt = ip_packet(HOST_IP, ip[12:16], 6, seg)
            self.send_frame(eth_frame(frame[6:12], HOST_MAC, 0x0800, pkt))
            log("TCP ACK sent")


def host_initiated(peer, delay):
    """After the guest is up, probe it: ARP, ICMP echo, TCP 9100."""
    if delay:
        time.sleep(delay)
    else:
        peer.ready_event.wait(timeout=30)
    log("HOST-INIT: starting probes")
    # ARP request for the guest (broadcast): the guest must answer
    # it (and learn our MAC).
    arp = struct.pack(">HHBBH", 1, 0x0800, 6, 4, 1) + HOST_MAC + HOST_IP + \
        bytes(6) + GUEST_IP
    peer.send_frame(eth_frame(BROADCAST, HOST_MAC, 0x0806, arp))
    log("HOST-INIT: ARP request sent")
    time.sleep(1)
    log(f"HOST-INIT: ARP reply seen: {peer.arp_reply_seen}")
    # ICMP echo request to the guest: it must reply.
    icmp = struct.pack(">BBHHH", 8, 0, 0, 0x1234, 1) + b"ping-data"
    icmp = icmp[:2] + struct.pack(">H", csum(icmp)) + icmp[4:]
    pkt = ip_packet(HOST_IP, GUEST_IP, 1, icmp)
    peer.send_frame(eth_frame(GUEST_MAC, HOST_MAC, 0x0800, pkt))
    log("HOST-INIT: ICMP echo request sent")
    time.sleep(1)
    log(f"HOST-INIT: ICMP echo reply seen: {peer.icmp_reply_seen}")
    # TCP connect to the guest's listen port 9100, retrying with a
    # fresh source port until the guest's netlisten is up (the
    # shell starts it a few seconds after boot).
    for attempt in range(20):
        if peer.hi_echo_ok:
            break
        peer.hi_port = 9200 + attempt
        peer.hi_seq = 5000 + attempt * 100
        peer.hi_state = "SYN_SENT"
        seg = tcp_segment(peer.hi_port, 9100, peer.hi_seq, 0, 0x02)
        pkt = ip_packet(HOST_IP, GUEST_IP, 6, seg)
        peer.send_frame(eth_frame(GUEST_MAC, HOST_MAC, 0x0800, pkt))
        log(f"HOST-INIT: TCP SYN to guest:9100 sent (attempt {attempt}, "
            f"sport={peer.hi_port})")
        for _ in range(10):
            time.sleep(0.1)
            if peer.hi_echo_ok or peer.hi_state == "CLOSED":
                break
        if peer.hi_state == "ESTABLISHED":
            for _ in range(20):
                time.sleep(0.1)
                if peer.hi_echo_ok:
                    break
    log(f"HOST-INIT: done (echo_ok={peer.hi_echo_ok})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=12345)
    ap.add_argument("--log", default=None)
    ap.add_argument("--hostinit", action="store_true")
    ap.add_argument("--delay", type=float, default=0)
    args = ap.parse_args()
    global LOG
    if args.log:
        LOG = open(args.log, "w")
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", args.port))
    srv.listen(1)
    log(f"peer listening on 127.0.0.1:{args.port}")
    conn, addr = srv.accept()
    log(f"QEMU connected from {addr}")
    peer = Peer(conn)
    if args.hostinit:
        threading.Thread(target=host_initiated, args=(peer, args.delay),
                         daemon=True).start()
    try:
        peer.recv_frames()
    except (BrokenPipeError, ConnectionResetError) as e:
        log(f"connection closed: {e}")
    log("peer exiting")


if __name__ == "__main__":
    main()
