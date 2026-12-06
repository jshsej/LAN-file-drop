"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A: 디스커버리 + UI)
UDP 멀티캐스트 + mDNS 로 같은 LAN 의 피어 찾기
"""
import argparse
import socket
import struct
import threading
import time
import uuid

import config
import mdns_packet as mp


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # 실제로 패킷은 보내지 않음
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Discovery:
    def __init__(self, name, http_port, ip=None):
        self.name = name.replace(".", "-")
        self.http_port = http_port
        self.id = uuid.uuid4().hex[:12]
        self.ip = ip or local_ip()
        self.service = config.SERVICE_TYPE
        self.host = f"filedrop-{self.id}.local"

        self.lock = threading.Lock()
        self.peer_table = {}
        self.running = False
        self.sock = None

    def start(self):
        self.sock = self.open_socket()
        self.running = True
        threading.Thread(target=self.recv_loop, daemon=True).start()
        threading.Thread(target=self.announce_loop, daemon=True).start()
        self.send(mp.build_query(self.service))
        self.announce()

    def stop(self):
        if not self.running:
            return
        self.announce(ttl=0)  # goodbye
        self.running = False
        self.sock.close()

    def peers(self):
        with self.lock:
            return sorted((dict(p) for p in self.peer_table.values()), key=lambda p: p["name"])

    def open_socket(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.bind(("", config.MDNS_PORT))  # Windows 는 그룹 주소로 bind 불가

        iface = socket.inet_aton(self.ip)
        mreq = struct.pack("4s4s", socket.inet_aton(config.MDNS_GROUP), iface)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, iface)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        s.settimeout(1.0)
        return s

    def send(self, data):
        try:
            self.sock.sendto(data, (config.MDNS_GROUP, config.MDNS_PORT))
        except OSError as e:
            print(f"[discovery] 송신 실패: {e}")

    def announce(self, ttl=config.RECORD_TTL):
        txt = {"id": self.id, "name": self.name}
        self.send(mp.build_announce(self.name, self.service, self.host,
                                    self.ip, self.http_port, txt, ttl))

    def announce_loop(self):
        next_at = time.time() + config.ANNOUNCE_INTERVAL
        while self.running:
            time.sleep(0.5)
            if time.time() >= next_at:
                self.announce()
                next_at = time.time() + config.ANNOUNCE_INTERVAL
            self.expire()

    def recv_loop(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = mp.parse_message(data)
            except (IndexError, struct.error, OSError):
                continue
            if msg["is_response"]:
                self.handle_response(msg)
            else:
                self.handle_query(msg)

    def handle_query(self, msg):
        for name, qtype in msg["questions"]:
            if qtype == mp.TYPE_PTR and ".".join(name) == self.service:
                self.announce()
                return

    def handle_response(self, msg):
        ptrs, srv, txt, a = [], {}, {}, {}
        for r in msg["records"]:
            key = ".".join(r["name"])
            if r["type"] == mp.TYPE_PTR and key == self.service:
                ptrs.append(r)
            elif r["type"] == mp.TYPE_SRV:
                srv[key] = r["data"]
            elif r["type"] == mp.TYPE_TXT:
                txt[key] = r["data"]
            elif r["type"] == mp.TYPE_A:
                a[key] = r["data"]

        # PTR -> SRV -> A
        with self.lock:
            for r in ptrs:
                inst = ".".join(r["data"])
                if r["ttl"] == 0:
                    self.peer_table.pop(inst, None)
                    continue
                if inst not in srv:
                    continue
                ip = a.get(".".join(srv[inst]["target"]))
                info = txt.get(inst, {})
                if ip is None or info.get("id") == self.id:
                    continue
                self.peer_table[inst] = {
                    "name": info.get("name", r["data"][0]), "ip": ip,
                    "port": srv[inst]["port"], "id": info.get("id", inst),
                    "last_seen": time.time(), "ttl": r["ttl"],
                }

    def expire(self):
        now = time.time()
        with self.lock:
            for inst in list(self.peer_table):
                p = self.peer_table[inst]
                if now - p["last_seen"] > p["ttl"]:
                    del self.peer_table[inst]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default=socket.gethostname())
    ap.add_argument("--port", type=int, default=config.HTTP_PORT)
    ap.add_argument("--ip")
    args = ap.parse_args()

    d = Discovery(args.name, args.port, ip=args.ip)
    d.start()
    print(f"'{d.name}' 알리는 중 ({d.ip}, id={d.id}). Ctrl+C 종료")
    try:
        while True:
            time.sleep(2)
            peers = d.peers()
            print(f"[{time.strftime('%H:%M:%S')}] 피어 {len(peers)}개: "
                  + ", ".join(f"{p['name']}({p['ip']}:{p['port']})" for p in peers))
    except KeyboardInterrupt:
        pass
    finally:
        d.stop()


if __name__ == "__main__":
    main()
