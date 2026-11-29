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


def local_ip() -> str:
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
    def __init__(self, name: str, http_port: int, *, peer_id: str | None = None,
                 ip: str | None = None, group: str = config.MDNS_GROUP,
                 mdns_port: int = config.MDNS_PORT, on_change=None):
        self.name = name.replace(".", "-")[:60] or "peer"   # '.' 은 라벨 구분자라 쓸 수 없음
        self.http_port = http_port
        self.id = peer_id or uuid.uuid4().hex[:12]
        self.ip = ip or local_ip()
        self.group = group
        self.mdns_port = mdns_port
        self.on_change = on_change                # 피어 목록이 바뀌면 호출 (UI 갱신용)

        self.service = config.SERVICE_TYPE
        self.host = f"filedrop-{self.id}.local"   # 호스트 이름이 겹치지 않게 id 를 넣음

        self._lock = threading.Lock()
        self._peers: dict[str, dict] = {}         # 인스턴스 이름(소문자) -> 피어 정보
        self._srv: dict[str, dict] = {}           # 레코드 캐시 (여러 패킷에 나뉘어 와도 합칠 수 있게)
        self._txt: dict[str, dict] = {}
        self._a: dict[str, str] = {}
        self._running = False
        self._sock: socket.socket | None = None
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------ 공개 API

    def start(self) -> None:
        self._sock = self._open_socket()
        self._running = True
        for target in (self._recv_loop, self._announce_loop):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)
        self._send(mp.build_query(self.service))
        self._announce()

    def stop(self) -> None:
        if not self._running:
            return
        self._announce(ttl=0)                      # goodbye
        self._running = False
        for t in self._threads:
            t.join(timeout=2)
        self._sock.close()

    def peers(self) -> list[dict]:
        """[{"name", "ip", "port", "id", "last_seen"}, ...] 이름순"""
        with self._lock:
            return sorted((dict(p) for p in self._peers.values()), key=lambda p: p["name"])

    # ------------------------------------------------------------ 소켓

    def _open_socket(self) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        # 같은 포트를 다른 프로그램(OS 의 mDNS 서비스, 같은 PC 의 두 번째 피어)과 함께 쓰기 위해
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):        # macOS/Linux 에만 있음
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        # Windows 는 멀티캐스트 그룹 주소로 bind 할 수 없어 모든 주소("")로 bind
        s.bind(("", self.mdns_port))

        iface = socket.inet_aton(self.ip)
        # 그룹 가입: 이 인터페이스로 들어오는 224.0.0.251 패킷을 받겠다 (IGMP Join 이 나감)
        mreq = struct.pack("4s4s", socket.inet_aton(self.group), iface)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        # 보낼 때 쓸 인터페이스 (랜카드가 여러 개인 PC 대비)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, iface)
        # RFC 6762 11장: mDNS 는 IP TTL 255 로 보낸다. 224.0.0.0/24 는 링크 로컬이라 라우터를 넘지 않음
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        # 내가 보낸 패킷을 같은 PC 의 다른 프로세스도 받게 (한 PC 에서 피어 두 개 테스트용)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        # Windows 에서 recvfrom 이 Ctrl+C 로 안 깨지는 문제 -> 1초마다 깨어나 종료 플래그 확인
        s.settimeout(1.0)
        return s

    def _send(self, data: bytes) -> None:
        try:
            self._sock.sendto(data, (self.group, self.mdns_port))
        except OSError as e:
            print(f"[discovery] 송신 실패: {e}")

    def _announce(self, ttl: int = config.RECORD_TTL) -> None:
        txt = {"id": self.id, "name": self.name}
        self._send(mp.build_announce(self.name, self.service, self.host,
                                     self.ip, self.http_port, txt, ttl))

    # ------------------------------------------------------------ 스레드

    def _announce_loop(self) -> None:
        next_at = time.monotonic() + config.ANNOUNCE_INTERVAL
        while self._running:
            time.sleep(0.5)
            if time.monotonic() >= next_at:
                self._announce()
                next_at = time.monotonic() + config.ANNOUNCE_INTERVAL
            self._expire()

    def _recv_loop(self) -> None:
        while self._running:
            try:
                data, addr = self._sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break                               # stop() 에서 소켓이 닫힘
            try:
                msg = mp.parse_message(data)
            except mp.PacketError:
                continue                            # 깨진 패킷은 무시
            if msg.is_response:
                self._handle_response(msg)
            else:
                self._handle_query(msg)

    # ------------------------------------------------------------ 처리

    def _handle_query(self, msg: mp.Message) -> None:
        service_l = mp.split_name(self.service)
        for q in msg.questions:
            if q.qtype in (mp.TYPE_PTR, mp.TYPE_ANY) and mp.same_name(q.name, service_l):
                self._announce()
                return

    def _handle_response(self, msg: mp.Message) -> None:
        service_l = mp.split_name(self.service)
        now = time.monotonic()
        changed = False
        with self._lock:
            # 1) 고유 레코드(SRV/TXT/A)는 캐시에 먼저 넣는다
            for r in msg.records:
                key = ".".join(r.name).lower()
                if r.rtype == mp.TYPE_SRV:
                    self._srv[key] = r.data
                elif r.rtype == mp.TYPE_TXT:
                    self._txt[key] = r.data
                elif r.rtype == mp.TYPE_A:
                    self._a[key] = r.data
            # 2) 우리 서비스의 PTR 이 가리키는 인스턴스마다 피어를 갱신
            for r in msg.records:
                if r.rtype != mp.TYPE_PTR or not mp.same_name(r.name, service_l):
                    continue
                inst = ".".join(r.data).lower()
                if r.ttl == 0:                                  # goodbye
                    if self._peers.pop(inst, None):
                        changed = True
                    continue
                peer = self._build_peer(inst, r.data[0], now, r.ttl)
                if peer is None or peer["id"] == self.id:      # 정보 부족 / 나 자신
                    continue
                old = self._peers.get(inst)
                if old is None or any(old[k] != peer[k] for k in ("name", "ip", "port")):
                    changed = True
                self._peers[inst] = peer
        if changed:
            self._notify()

    def _build_peer(self, inst: str, label: str, now: float, ttl: int) -> dict | None:
        srv = self._srv.get(inst)
        if not srv:
            return None
        ip = self._a.get(".".join(srv["target"]).lower())
        if not ip:
            return None
        txt = self._txt.get(inst, {})
        return {"name": txt.get("name", label), "ip": ip, "port": srv["port"],
                "id": txt.get("id", inst), "last_seen": now, "ttl": ttl}

    def _expire(self) -> None:
        now = time.monotonic()
        with self._lock:
            dead = [k for k, p in self._peers.items() if now - p["last_seen"] > p["ttl"]]
            for k in dead:
                del self._peers[k]
        if dead:
            self._notify()

    def _notify(self) -> None:
        if self.on_change:
            try:
                self.on_change(self.peers())
            except Exception as e:                  # UI 쪽 오류가 수신 스레드를 죽이지 않게
                print(f"[discovery] on_change 오류: {e}")


# ---------------------------------------------------------------- 단독 실행

def main():
    ap = argparse.ArgumentParser(description="mDNS 피어 발견 테스트")
    ap.add_argument("--name", default=socket.gethostname())
    ap.add_argument("--port", type=int, default=config.HTTP_PORT, help="알릴 HTTP 포트")
    ap.add_argument("--ip", help="사용할 인터페이스 IP (자동 감지가 틀릴 때)")
    ap.add_argument("--mdns-port", type=int, default=config.MDNS_PORT,
                    help="5353 이 막혔을 때 다른 포트로 테스트")
    args = ap.parse_args()

    def show(peers):
        print(f"\n[{time.strftime('%H:%M:%S')}] 피어 {len(peers)}개")
        for p in peers:
            print(f"  - {p['name']:<20} {p['ip']}:{p['port']}  (id={p['id']})")

    d = Discovery(args.name, args.port, ip=args.ip, mdns_port=args.mdns_port, on_change=show)
    d.start()
    print(f"'{d.name}' 알리는 중 ({d.ip}, id={d.id}, mDNS {d.group}:{d.mdns_port}). Ctrl+C 종료")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        d.stop()
        print("goodbye 전송 후 종료")


if __name__ == "__main__":
    main()
