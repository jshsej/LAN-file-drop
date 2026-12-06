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

struct 로만 처리한다. 형식 문자열의 "!" 는 네트워크 바이트 오더(빅엔디언)라는 뜻이다.
잘못된 패킷이 오면 IndexError / struct.error 가 나고, discovery.py 에서 잡아서 무시한다.
"""
import socket
import struct

# 레코드 타입 (RFC 1035, RFC 2782)
TYPE_A = 1      # IPv4 주소
TYPE_PTR = 12   # 서비스 타입 -> 인스턴스 이름
TYPE_TXT = 16   # key=value 부가 정보
TYPE_SRV = 33   # 인스턴스 -> 호스트 이름 + 포트

CLASS_IN = 1
CACHE_FLUSH = 0x8000     # mDNS: class 최상위 비트. "이 이름의 예전 값은 버려라" (RFC 6762 10.2)

FLAGS_QUERY = 0x0000
FLAGS_RESPONSE = 0x8400  # QR=1(응답), AA=1(권한 있는 응답)


# ---------------------------------------------------------------- 이름 처리

def split_name(name):
    """'a.b.local' -> ['a', 'b', 'local']"""
    return name.rstrip(".").split(".")


def encode_labels(labels):
    """DNS 이름 인코딩: 각 라벨을 [길이 1바이트][내용] 으로 이어 붙이고 0x00 으로 끝낸다.
    예) ['_tcp','local'] -> b'\\x04_tcp\\x05local\\x00'"""
    out = b""
    for label in labels:
        raw = label.encode("utf-8")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def decode_labels(data, offset):
    """offset 위치의 이름을 읽어 (라벨 목록, 이름 다음 위치)를 돌려준다.

    이름 압축(RFC 1035 4.1.4): 길이 바이트의 상위 2비트가 11 이면
    뒤 14비트가 '패킷 안에서 이름이 이어지는 위치'를 가리키는 포인터다.
    다른 기기(macOS, 프린터 등)가 보낸 패킷은 압축을 쓰므로 처리해야 한다.
    """
    labels = []
    end = None               # 첫 포인터를 만났을 때, 호출자에게 돌려줄 '다음 위치'
    while True:
        length = data[offset]
        if length & 0xC0 == 0xC0:                       # 압축 포인터
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            continue
        offset += 1
        if length == 0:                                 # 이름 끝
            break
        labels.append(data[offset:offset + length].decode("utf-8", errors="replace"))
        offset += length
    if end is None:
        end = offset
    return labels, end


# ---------------------------------------------------------------- TXT

def encode_txt(items):
    """TXT rdata: 문자열마다 [길이 1바이트][key=value] (RFC 6763 6장)"""
    out = b""
    for k, v in items.items():
        raw = f"{k}={v}".encode("utf-8")
        out += bytes([len(raw)]) + raw
    return out


def decode_txt(rdata):
    items, i = {}, 0
    while i < len(rdata):
        n = rdata[i]
        entry = rdata[i + 1:i + 1 + n].decode("utf-8", errors="replace")
        i += 1 + n
        key, _, value = entry.partition("=")
        items[key] = value
    return items


# ---------------------------------------------------------------- 메시지 만들기

def make_record(name, rtype, ttl, rdata, flush):
    """레코드 1개: 이름 + type(2) + class(2) + ttl(4) + rdlength(2) + rdata"""
    rclass = CLASS_IN | (CACHE_FLUSH if flush else 0)
    return encode_labels(name) + struct.pack("!HHIH", rtype, rclass, ttl, len(rdata)) + rdata


def build_query(service):
    """'이 서비스 가진 기기 있나요?' PTR 질의 (id 는 mDNS 에서 0)"""
    header = struct.pack("!HHHHHH", 0, FLAGS_QUERY, 1, 0, 0, 0)
    question = encode_labels(split_name(service)) + struct.pack("!HH", TYPE_PTR, CLASS_IN)
    return header + question


def build_announce(instance, service, host, ip, port, txt, ttl):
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
    instance_l = [instance] + service_l
    host_l = split_name(host)

    srv = struct.pack("!HHH", 0, 0, port) + encode_labels(host_l)   # priority, weight, port, target
    answers = [
        make_record(service_l, TYPE_PTR, ttl, encode_labels(instance_l), flush=False),
        make_record(instance_l, TYPE_SRV, ttl, srv, flush=True),
        make_record(instance_l, TYPE_TXT, ttl, encode_txt(txt), flush=True),
        make_record(host_l, TYPE_A, ttl, socket.inet_aton(ip), flush=True),
    ]
    header = struct.pack("!HHHHHH", 0, FLAGS_RESPONSE, 0, len(answers), 0, 0)
    return header + b"".join(answers)


# ---------------------------------------------------------------- 메시지 파싱

def parse_message(data):
    """바이트 -> {"is_response": bool, "questions": [(이름, type)], "records": [dict, ...]}
    record dict = {"name": 라벨 목록, "type": 숫자, "ttl": 숫자, "data": 타입별 값}"""
    _id, flags, qd, an, ns, ar = struct.unpack_from("!HHHHHH", data, 0)
    msg = {"is_response": bool(flags & 0x8000), "questions": [], "records": []}
    off = 12

    for _ in range(qd):
        name, off = decode_labels(data, off)
        qtype, _qclass = struct.unpack_from("!HH", data, off)
        off += 4
        msg["questions"].append((name, qtype))

    for _ in range(an + ns + ar):          # answer + authority + additional 을 모두 본다
        name, off = decode_labels(data, off)
        rtype, _rclass, ttl, rdlen = struct.unpack_from("!HHIH", data, off)
        off += 10
        rdata_off, off = off, off + rdlen

        if rtype == TYPE_PTR:
            # rdata 안의 이름도 압축 포인터를 쓸 수 있어서 '패킷 전체' 기준으로 읽는다
            value, _ = decode_labels(data, rdata_off)
        elif rtype == TYPE_SRV:
            _prio, _weight, port = struct.unpack_from("!HHH", data, rdata_off)
            target, _ = decode_labels(data, rdata_off + 6)
            value = {"port": port, "target": target}
        elif rtype == TYPE_TXT:
            value = decode_txt(data[rdata_off:off])
        elif rtype == TYPE_A:
            value = socket.inet_ntoa(data[rdata_off:off])
        else:
            value = None                    # 우리가 쓰지 않는 레코드 (AAAA 등)
        msg["records"].append({"name": name, "type": rtype, "ttl": ttl, "data": value})
    return msg
