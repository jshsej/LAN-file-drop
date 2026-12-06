"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A: 디스커버리 + UI)
mDNS(RFC 6762) / DNS-SD(RFC 6763) 패킷 생성·파싱
"""
import socket
import struct

TYPE_A = 1
TYPE_PTR = 12
TYPE_TXT = 16
TYPE_SRV = 33

CLASS_IN = 1
CACHE_FLUSH = 0x8000

FLAGS_QUERY = 0x0000
FLAGS_RESPONSE = 0x8400  # QR=1, AA=1


def split_name(name):
    return name.rstrip(".").split(".")


def encode_labels(labels):
    out = b""
    for label in labels:
        raw = label.encode("utf-8")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def decode_labels(data, offset):
    labels = []
    end = None
    while True:
        length = data[offset]
        if length & 0xC0 == 0xC0:  # 압축 포인터
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            continue
        offset += 1
        if length == 0:
            break
        labels.append(data[offset:offset + length].decode("utf-8", errors="replace"))
        offset += length
    if end is None:
        end = offset
    return labels, end


def encode_txt(items):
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


def make_record(name, rtype, ttl, rdata, flush):
    rclass = CLASS_IN | (CACHE_FLUSH if flush else 0)
    return encode_labels(name) + struct.pack("!HHIH", rtype, rclass, ttl, len(rdata)) + rdata


def build_query(service):
    header = struct.pack("!HHHHHH", 0, FLAGS_QUERY, 1, 0, 0, 0)
    question = encode_labels(split_name(service)) + struct.pack("!HH", TYPE_PTR, CLASS_IN)
    return header + question


def build_announce(instance, service, host, ip, port, txt, ttl):
    # ttl=0 이면 goodbye
    service_l = split_name(service)
    instance_l = [instance] + service_l
    host_l = split_name(host)

    srv = struct.pack("!HHH", 0, 0, port) + encode_labels(host_l)
    answers = [
        make_record(service_l, TYPE_PTR, ttl, encode_labels(instance_l), flush=False),  # 공유 이름
        make_record(instance_l, TYPE_SRV, ttl, srv, flush=True),
        make_record(instance_l, TYPE_TXT, ttl, encode_txt(txt), flush=True),
        make_record(host_l, TYPE_A, ttl, socket.inet_aton(ip), flush=True),
    ]
    header = struct.pack("!HHHHHH", 0, FLAGS_RESPONSE, 0, len(answers), 0, 0)
    return header + b"".join(answers)


def parse_message(data):
    _id, flags, qd, an, ns, ar = struct.unpack_from("!HHHHHH", data, 0)
    msg = {"is_response": bool(flags & 0x8000), "questions": [], "records": []}
    off = 12

    for _ in range(qd):
        name, off = decode_labels(data, off)
        qtype, _qclass = struct.unpack_from("!HH", data, off)
        off += 4
        msg["questions"].append((name, qtype))

    for _ in range(an + ns + ar):
        name, off = decode_labels(data, off)
        rtype, _rclass, ttl, rdlen = struct.unpack_from("!HHIH", data, off)
        off += 10
        rdata_off, off = off, off + rdlen

        if rtype == TYPE_PTR:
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
            value = None
        msg["records"].append({"name": name, "type": rtype, "ttl": ttl, "data": value})
    return msg
