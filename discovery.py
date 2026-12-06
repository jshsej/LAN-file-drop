"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A: 디스커버리 + UI)

UDP 멀티캐스트 + mDNS/DNS-SD 로 같은 LAN 의 피어를 자동으로 찾는다.

동작:
  1) 시작하면 PTR 질의를 보내고(지금 있는 피어들이 응답), 내 서비스를 알린다.
  2) ANNOUNCE_INTERVAL 마다 다시 알린다. 레코드 TTL 은 RECORD_TTL.
  3) 누가 우리 서비스 타입을 질의하면 즉시 알림으로 응답한다.
  4) 받은 응답의 PTR/SRV/TXT/A 를 모아 피어 정보를 만든다.
  5) TTL 동안 소식이 없거나 TTL=0(goodbye)을 받으면 목록에서 지운다.
  6) 종료할 때 TTL=0 알림(goodbye)을 보낸다.

단독 실행 테스트:
  python discovery.py --name 보광 --port 8080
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
    """기본 경로로 나가는 인터페이스의 IP. UDP connect 는 패킷을 보내지 않는다."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Discovery:
    def __init__(self, name, http_port, ip=None):
        self.name = name.replace(".", "-")        # '.' 은 라벨 구분자라 이름에 쓸 수 없음
        self.http_port = http_port
        self.id = uuid.uuid4().hex[:12]           # 내 패킷을 내가 받았을 때 걸러 내는 용도
        self.ip = ip or local_ip()
        self.service = config.SERVICE_TYPE
        self.host = f"filedrop-{self.id}.local"   # 호스트 이름이 겹치지 않게 id 를 넣음

        self.lock = threading.Lock()
        self.peer_table = {}                      # 인스턴스 이름 -> 피어 정보
        self.running = False
        self.sock = None

    # ------------------------------------------------------------ 공개 API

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
        self.announce(ttl=0)                       # goodbye
        self.running = False
        self.sock.close()

    def peers(self):
        """[{"name", "ip", "port", "id", "last_seen", "ttl"}, ...] 이름순 복사본"""
        with self.lock:
            return sorted((dict(p) for p in self.peer_table.values()), key=lambda p: p["name"])

    # ------------------------------------------------------------ 소켓

    def open_socket(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        # 같은 포트를 다른 프로그램(OS 의 mDNS 서비스, 같은 PC 의 두 번째 피어)과 함께 쓰기 위해
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):        # macOS/Linux 에만 있음
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        # Windows 는 멀티캐스트 그룹 주소로 bind 할 수 없어 모든 주소("")로 bind
        s.bind(("", config.MDNS_PORT))

        iface = socket.inet_aton(self.ip)
        # 그룹 가입: 이 인터페이스로 들어오는 224.0.0.251 패킷을 받겠다 (IGMP Join 이 나감)
        mreq = struct.pack("4s4s", socket.inet_aton(config.MDNS_GROUP), iface)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        # 보낼 때 쓸 인터페이스 (가상 어댑터가 있는 Windows PC 대비)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, iface)
        # RFC 6762 11장: mDNS 는 IP TTL 255 로 보낸다. 224.0.0.0/24 는 링크 로컬이라 라우터를 넘지 않음
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        # 내가 보낸 패킷을 같은 PC 의 다른 프로세스도 받게 (한 PC 에서 피어 두 개 테스트용)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        # Windows 에서 recvfrom 이 Ctrl+C 로 안 깨지는 문제 -> 1초마다 깨어나 종료 플래그 확인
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

    # ------------------------------------------------------------ 스레드

    def announce_loop(self):
        """ANNOUNCE_INTERVAL 마다 알리고, 오래된 피어를 지운다."""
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
                break                               # stop() 에서 소켓이 닫힘
            try:
                msg = mp.parse_message(data)
            except (IndexError, struct.error, OSError):
                continue                            # 깨진 패킷은 무시
            if msg["is_response"]:
                self.handle_response(msg)
            else:
                self.handle_query(msg)

    # ------------------------------------------------------------ 처리

    def handle_query(self, msg):
        """누가 우리 서비스를 찾으면 바로 알림으로 응답"""
        for name, qtype in msg["questions"]:
            if qtype == mp.TYPE_PTR and ".".join(name) == self.service:
                self.announce()
                return

    def handle_response(self, msg):
        # 1) 이 패킷의 레코드를 종류별로 모은다 (키: 이름 문자열)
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

        # 2) PTR -> SRV -> A 순서로 따라가 피어 정보를 만든다
        with self.lock:
            for r in ptrs:
                inst = ".".join(r["data"])
                if r["ttl"] == 0:                   # goodbye
                    self.peer_table.pop(inst, None)
                    continue
                if inst not in srv:
                    continue
                ip = a.get(".".join(srv[inst]["target"]))
                info = txt.get(inst, {})
                if ip is None or info.get("id") == self.id:   # 정보 부족 / 나 자신
                    continue
                self.peer_table[inst] = {
                    "name": info.get("name", r["data"][0]), "ip": ip,
                    "port": srv[inst]["port"], "id": info.get("id", inst),
                    "last_seen": time.time(), "ttl": r["ttl"],
                }

    def expire(self):
        """TTL 동안 알림이 없던 피어(강제 종료 등)를 지운다."""
        now = time.time()
        with self.lock:
            for inst in list(self.peer_table):
                p = self.peer_table[inst]
                if now - p["last_seen"] > p["ttl"]:
                    del self.peer_table[inst]


# ---------------------------------------------------------------- 단독 실행

def main():
    ap = argparse.ArgumentParser(description="mDNS 피어 발견 테스트")
    ap.add_argument("--name", default=socket.gethostname())
    ap.add_argument("--port", type=int, default=config.HTTP_PORT, help="알릴 HTTP 포트")
    ap.add_argument("--ip", help="사용할 인터페이스 IP (자동 감지가 틀릴 때)")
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
        print("goodbye 전송 후 종료")


if __name__ == "__main__":
    main()
