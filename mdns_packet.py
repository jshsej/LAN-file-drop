"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A: 디스커버리 + UI)

mDNS(RFC 6762) / DNS-SD(RFC 6763) 메시지를 바이트 단위로 직접 만들고 파싱한다.
mDNS 메시지는 일반 DNS 메시지(RFC 1035 4장)와 형식이 같다.

    +---------------------+
    | Header (12 bytes)   |  id, flags, qdcount, ancount, nscount, arcount
    +---------------------+
    | Question            |  이름 + type(2) + class(2)
    +---------------------+
    | Answer / Authority / Additional  (Resource Record)
    |   이름 + type(2) + class(2) + ttl(4) + rdlength(2) + rdata
    +---------------------+

외부 라이브러리 없이 struct 로만 처리한다. 모든 정수는 네트워크 바이트 오더(빅엔디언, "!")다.
"""
import socket
import struct
from dataclasses import dataclass, field

# 레코드 타입 (RFC 1035, RFC 2782)
TYPE_A = 1      # IPv4 주소
TYPE_PTR = 12   # 서비스 타입 -> 인스턴스 이름
TYPE_TXT = 16   # key=value 부가 정보
TYPE_SRV = 33   # 인스턴스 -> 호스트 이름 + 포트
TYPE_ANY = 255

CLASS_IN = 1
CACHE_FLUSH = 0x8000    # mDNS: class 최상위 비트. "이 이름의 예전 값은 버려라" (RFC 6762 10.2)
QU_BIT = 0x8000         # mDNS 질문: 유니캐스트 응답 요청 비트 (RFC 6762 5.4)

FLAGS_QUERY = 0x0000
FLAGS_RESPONSE = 0x8400  # QR=1(응답), AA=1(권한 있는 응답)

HEADER = struct.Struct("!HHHHHH")   # id, flags, qd, an, ns, ar
RR_FIXED = struct.Struct("!HHIH")   # type, class, ttl, rdlength
SRV_FIXED = struct.Struct("!HHH")   # priority, weight, port


class PacketError(ValueError):
    """잘못된(잘린, 루프 있는) 패킷"""


# ---------------------------------------------------------------- 이름 처리

def split_name(name: str) -> list[str]:
    """'a.b.local' -> ['a', 'b', 'local']"""
    return [p for p in name.rstrip(".").split(".") if p]


def encode_labels(labels: list[str]) -> bytes:
    """DNS 이름 인코딩: 각 라벨을 [길이 1바이트][내용] 으로 이어 붙이고 0x00 으로 끝낸다.
    예) ['_filedrop','_tcp','local'] -> b'\\x09_filedrop\\x04_tcp\\x05local\\x00'
    (이 구현은 보낼 때 압축을 쓰지 않는다. 압축은 선택 사항이다.)"""
    out = bytearray()
    for label in labels:
        raw = label.encode("utf-8")
        if not 0 < len(raw) <= 63:
            raise PacketError(f"라벨 길이는 1~63바이트여야 함: {label!r}")
        out.append(len(raw))
        out += raw
    out.append(0)
    return bytes(out)


def decode_labels(data: bytes, offset: int) -> tuple[list[str], int]:
    """offset 위치의 이름을 읽어 (라벨 목록, 이름 다음 위치)를 돌려준다.

    이름 압축(RFC 1035 4.1.4): 길이 바이트의 상위 2비트가 11 이면
    뒤 14비트가 '패킷 안에서 이름이 이어지는 위치'를 가리키는 포인터다.
    다른 구현(macOS, Avahi 등)이 보낸 패킷은 압축을 쓰므로 반드시 처리해야 한다.
    """
    labels = []
    end = None          # 첫 포인터를 만났을 때, 호출자에게 돌려줄 '다음 위치'
    jumps = 0
    while True:
        if offset >= len(data):
            raise PacketError("이름이 패킷 끝을 넘어감")
        length = data[offset]
        if length & 0xC0 == 0xC0:                       # 압축 포인터
            if offset + 1 >= len(data):
                raise PacketError("포인터가 잘림")
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            jumps += 1
            if jumps > 32:                              # 악의적인 포인터 루프 방지
                raise PacketError("압축 포인터 루프")
            continue
        if length & 0xC0:
            raise PacketError("지원하지 않는 라벨 형식")
        offset += 1
        if length == 0:                                 # 이름 끝
            break
        if offset + length > len(data):
            raise PacketError("라벨이 잘림")
        labels.append(data[offset:offset + length].decode("utf-8", errors="replace"))
        offset += length
    return labels, (end if end is not None else offset)


def same_name(a: list[str], b: list[str]) -> bool:
    """DNS 이름 비교는 대소문자를 구분하지 않는다."""
    return [x.lower() for x in a] == [y.lower() for y in b]


# ---------------------------------------------------------------- 레코드

@dataclass
class Question:
    name: list[str]
    qtype: int
    qclass: int


@dataclass
class Record:
    name: list[str]
    rtype: int
    rclass: int          # cache-flush 비트를 뗀 값
    cache_flush: bool
    ttl: int
    data: object = None  # PTR: list[str] / SRV: dict / TXT: dict / A: str / 그 외: bytes


@dataclass
class Message:
    id: int
    flags: int
    questions: list[Question] = field(default_factory=list)
    records: list[Record] = field(default_factory=list)   # answer + authority + additional

    @property
    def is_response(self) -> bool:
        return bool(self.flags & 0x8000)


def encode_txt(items: dict[str, str]) -> bytes:
    """TXT rdata: 문자열마다 [길이 1바이트][key=value] (RFC 6763 6장)"""
    out = bytearray()
    for k, v in items.items():
        raw = f"{k}={v}".encode("utf-8")[:255]
        out.append(len(raw))
        out += raw
    return bytes(out) or b"\x00"   # 빈 TXT 도 길이 0 문자열 하나는 있어야 함


def decode_txt(rdata: bytes) -> dict[str, str]:
    items, i = {}, 0
    while i < len(rdata):
        n = rdata[i]
        entry = rdata[i + 1:i + 1 + n].decode("utf-8", errors="replace")
        i += 1 + n
        if not entry:
            continue
        key, _, value = entry.partition("=")
        items[key.lower()] = value
    return items


def _rr(name: list[str], rtype: int, ttl: int, rdata: bytes, flush: bool) -> bytes:
    rclass = CLASS_IN | (CACHE_FLUSH if flush else 0)
    return encode_labels(name) + RR_FIXED.pack(rtype, rclass, ttl, len(rdata)) + rdata


# ---------------------------------------------------------------- 메시지 만들기

def build_query(service: str) -> bytes:
    """'이 서비스 가진 기기 있나요?' PTR 질의 (id 는 mDNS 에서 0)"""
    header = HEADER.pack(0, FLAGS_QUERY, 1, 0, 0, 0)
    question = encode_labels(split_name(service)) + struct.pack("!HH", TYPE_PTR, CLASS_IN)
    return header + question


def build_announce(instance: str, service: str, host: str, ip: str, port: int,
                   txt: dict[str, str], ttl: int) -> bytes:
    """내 서비스를 알리는 응답 메시지. DNS-SD 에 필요한 레코드 4개를 한 번에 담는다.

    PTR  _filedrop._tcp.local        -> 보광-PC._filedrop._tcp.local   (이런 인스턴스가 있다)
    SRV  보광-PC._filedrop._tcp.local -> filedrop-xxxx.local : 8080   (어느 호스트, 어느 포트)
    TXT  보광-PC._filedrop._tcp.local -> id=..., name=...             (부가 정보)
    A    filedrop-xxxx.local          -> 192.168.0.12                  (호스트의 IP)

    ttl=0 이면 '이제 없어짐'(goodbye) 이 된다 (RFC 6762 10.1).
    PTR 은 여러 기기가 공유하는 이름이라 cache-flush 를 켜지 않고,
    SRV/TXT/A 는 내 것만 있는 고유 레코드라 cache-flush 를 켠다.
    """
    service_l = split_name(service)
    instance_l = [instance] + service_l       # 인스턴스 이름 첫 라벨에는 공백·한글도 허용
    host_l = split_name(host)

    srv = SRV_FIXED.pack(0, 0, port) + encode_labels(host_l)
    answers = [
        _rr(service_l, TYPE_PTR, ttl, encode_labels(instance_l), flush=False),
        _rr(instance_l, TYPE_SRV, ttl, srv, flush=True),
        _rr(instance_l, TYPE_TXT, ttl, encode_txt(txt), flush=True),
        _rr(host_l, TYPE_A, ttl, socket.inet_aton(ip), flush=True),
    ]
    header = HEADER.pack(0, FLAGS_RESPONSE, 0, len(answers), 0, 0)
    return header + b"".join(answers)


# ---------------------------------------------------------------- 메시지 파싱

def parse_message(data: bytes) -> Message:
    if len(data) < HEADER.size:
        raise PacketError("헤더보다 짧음")
    mid, flags, qd, an, ns, ar = HEADER.unpack_from(data, 0)
    msg = Message(mid, flags)
    off = HEADER.size

    for _ in range(qd):
        name, off = decode_labels(data, off)
        if off + 4 > len(data):
            raise PacketError("질문이 잘림")
        qtype, qclass = struct.unpack_from("!HH", data, off)
        off += 4
        msg.questions.append(Question(name, qtype, qclass & ~QU_BIT))

    for _ in range(an + ns + ar):
        name, off = decode_labels(data, off)
        if off + RR_FIXED.size > len(data):
            raise PacketError("레코드 헤더가 잘림")
        rtype, rclass, ttl, rdlen = RR_FIXED.unpack_from(data, off)
        off += RR_FIXED.size
        if off + rdlen > len(data):
            raise PacketError("rdata 가 잘림")
        rdata_off, off = off, off + rdlen

        rec = Record(name, rtype, rclass & ~CACHE_FLUSH, bool(rclass & CACHE_FLUSH), ttl)
        if rtype == TYPE_PTR:
            # rdata 안의 이름도 압축 포인터를 쓸 수 있으므로 '패킷 전체' 기준으로 읽는다
            rec.data, _ = decode_labels(data, rdata_off)
        elif rtype == TYPE_SRV:
            prio, weight, port = SRV_FIXED.unpack_from(data, rdata_off)
            target, _ = decode_labels(data, rdata_off + SRV_FIXED.size)
            rec.data = {"priority": prio, "weight": weight, "port": port, "target": target}
        elif rtype == TYPE_TXT:
            rec.data = decode_txt(data[rdata_off:off])
        elif rtype == TYPE_A and rdlen == 4:
            rec.data = socket.inet_ntoa(data[rdata_off:off])
        else:
            rec.data = data[rdata_off:off]
        msg.records.append(rec)
    return msg
