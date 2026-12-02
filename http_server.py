"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 서버 담당 : 지시현 (B)
- TCP 소켓으로 HTTP/1.1 요청을 받아 파일을 보내준다.
- Range 요청(RFC 9110)을 지원해서 끊긴 지점부터 이어받을 수 있다.
- 접속마다 스레드를 하나씩 만들어 여러 명을 동시에 처리한다.
- POST /offer 로 전송 제안을 받고, 수락(200) / 거절(403)로 답한다.

다른 모듈에서 쓰는 법:
    import http_server
    http_server.start_server_in_background(on_offer=팝업함수)   # 서버 켜기
    file_id = http_server.register_file("보낼/파일/경로")        # 보낼 파일 등록
"""
import hashlib
import json
import os
import re
import socket
import threading
import uuid

from config import HTTP_PORT, SHARE_DIR
from http_common import recv_headers, parse_request, parse_range, recv_body

HOST = "0.0.0.0"
MAX_OFFER_SIZE = 64 * 1024
FILE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")

# ---------------- 보낼 파일 등록 목록 ----------------
_files = {}
_files_lock = threading.Lock()


def register_file(path):
    """보낼 파일을 등록하고 file_id를 돌려준다. (C의 클라이언트가 offer 보내기 전에 호출)"""
    file_id = uuid.uuid4().hex
    with _files_lock:
        _files[file_id] = path
    return file_id


def lookup_file(file_id):
    """file_id로 등록된 파일 경로를 찾는다. 없으면 None."""
    with _files_lock:
        return _files.get(file_id)


# ---------------- 응답 보내기 ----------------
def send_response(conn, status, headers, body=b""):
    """상태 줄 + 헤더들 + 빈 줄 (+ 본문)을 보낸다."""
    lines = [f"HTTP/1.1 {status}"]
    for name, value in headers.items():
        lines.append(f"{name}: {value}")
    head = "\r\n".join(lines) + "\r\n\r\n"
    conn.sendall(head.encode() + body)


def send_error(conn, status):
    """404 같은 오류를 짧은 글자와 함께 보낸다."""
    body = f"{status}\n".encode()
    send_response(conn, status, {
        "Content-Type": "text/plain",
        "Content-Length": len(body),
        "Connection": "close",
    }, body)


# ---------------- ETag (C 통합 시 추가) ----------------
_etag_cache = {}
_etag_lock = threading.Lock()


def file_etag(file_path):
    """파일 내용의 SHA-256을 큰따옴표로 감싼 강한 ETag. (경로, 크기, 수정 시각)이 같으면 다시 계산하지 않는다."""
    st = os.stat(file_path)
    key = (os.path.abspath(file_path), st.st_size, st.st_mtime_ns)
    with _etag_lock:
        if key in _etag_cache:
            return _etag_cache[key]
    digest = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            digest.update(chunk)
    etag = f'"{digest.hexdigest()}"'
    with _etag_lock:
        _etag_cache[key] = etag
    return etag


# ---------------- GET /files/<id> ----------------
def handle_get_file(conn, path, headers, share_dir=None, progress=None):
    """GET /files/<id> → 200(전체) / 206(일부) / 416(범위 오류) / 404 / 400
    share_dir: 파일을 찾을 공유 폴더 (없으면 config의 SHARE_DIR)
    progress : progress(보낸 바이트, 전체 크기)로 진행률을 알려 줄 함수 (선택)"""
    file_id = path[len("/files/"):]

    # file_id는 uuid4().hex라서 영문·숫자·_- 만 허용한다.
    # ("/", ".." 만 막으면 Windows에서 "C:main.py" 같은 드라이브 경로로 공유 폴더 밖 파일을 읽을 수 있다)
    if not FILE_ID_RE.fullmatch(file_id):
        send_error(conn, "400 Bad Request")
        return

    file_path = lookup_file(file_id)
    if file_path is None:
        file_path = os.path.join(share_dir or SHARE_DIR, file_id)

    if not os.path.isfile(file_path):
        send_error(conn, "404 Not Found")
        return

    size = os.path.getsize(file_path)
    etag = file_etag(file_path)

    range_value = headers.get("range")
    # If-Range(RFC 9110 §13.1.5): ETag가 다르면 Range를 무시하고 전체를 200으로 보낸다.
    if_range = headers.get("if-range")
    if range_value and if_range is not None and if_range != etag:
        range_value = None

    r = parse_range(range_value, size)

    if r == "invalid":
        send_response(conn, "416 Range Not Satisfiable", {
            "Content-Range": f"bytes */{size}",
            "Content-Length": 0,
            "Connection": "close",
        })
        return

    if r is None:
        start, end = 0, size - 1
        status = "200 OK"
    else:
        start, end = r
        status = "206 Partial Content"

    length = end - start + 1

    resp_headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": length,
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Connection": "close",
    }
    if status.startswith("206"):
        resp_headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    send_response(conn, status, resp_headers)

    with open(file_path, "rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            chunk = f.read(min(64 * 1024, remaining))
            if not chunk:
                break
            conn.sendall(chunk)
            remaining -= len(chunk)
            if progress:
                progress(end + 1 - remaining, size)

    name = threading.current_thread().name
    print(f"[{name}] {status}  bytes {start}-{end}/{size} 전송 완료")


# ---------------- POST /offer ----------------
def handle_offer(conn, addr, headers, rest):
    """POST /offer → 받는 사람에게 물어보고 수락이면 200, 거절이면 403"""
    cl = headers.get("content-length")
    if cl is None:
        send_error(conn, "411 Length Required")
        return
    try:
        length = int(cl)
    except ValueError:
        send_error(conn, "400 Bad Request")
        return
    if length < 0 or length > MAX_OFFER_SIZE:
        send_error(conn, "413 Content Too Large")
        return

    body = recv_body(conn, rest, length)

    try:
        offer = json.loads(body.decode("utf-8"))
        offer["name"] = str(offer["name"])
        offer["size"] = int(offer["size"])
        offer["file_id"] = str(offer["file_id"])
        offer["port"] = int(offer["port"])
    except (ValueError, KeyError, TypeError):
        send_error(conn, "400 Bad Request")
        return

    offer["sender_ip"] = addr[0]

    accepted = _on_offer(offer)

    reply = json.dumps({"accepted": accepted}).encode()
    status = "200 OK" if accepted else "403 Forbidden"
    send_response(conn, status, {
        "Content-Type": "application/json",
        "Content-Length": len(reply),
        "Connection": "close",
    }, reply)


def default_on_offer(offer):
    """UI가 없을 때 쓰는 기본 동작: 로그만 찍고 자동 수락 (테스트용)"""
    print(f"[offer] {offer['sender_ip']} 가 '{offer['name']}' "
          f"({offer['size']} bytes) 를 보내려 함 → 자동 수락")
    return True


_on_offer = default_on_offer


# ---------------- 손님 한 명 처리 (스레드) ----------------
def handle_client(conn, addr):
    """손님 한 명을 처리한다. 스레드 하나가 이 함수를 맡아서 실행한다."""
    name = threading.current_thread().name
    try:
        conn.settimeout(30)

        head, rest = recv_headers(conn)
        if head is None:
            return
        method, path, version, headers = parse_request(head)
        print(f"[{name}] {addr} {method} {path}  Range={headers.get('range')}")

        if method == "GET" and path.startswith("/files/"):
            handle_get_file(conn, path, headers)
        elif method == "POST" and path == "/offer":
            handle_offer(conn, addr, headers, rest)
        else:
            send_error(conn, "404 Not Found")

    except ValueError:
        send_error(conn, "400 Bad Request")
    except (ConnectionError, TimeoutError) as e:
        print(f"[{name}] 연결 끊김 또는 시간 초과: {e}")
    finally:
        conn.close()


# ---------------- 서버 시작 ----------------
def run_server(on_offer=default_on_offer):
    """서버를 켜고 계속 손님을 받는다. on_offer = 수락 여부를 물어보는 함수"""
    global _on_offer
    _on_offer = on_offer

    os.makedirs(SHARE_DIR, exist_ok=True)
    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind((HOST, HTTP_PORT))
    listen_sock.listen(16)
    print(f"[server] listening on {HOST}:{HTTP_PORT}")

    while True:
        conn, addr = listen_sock.accept()
        t = threading.Thread(target=handle_client, args=(conn, addr), daemon=True)
        t.start()
        print(f"[server] {addr} 접속 → {t.name} 배정 (일하는 직원 {threading.active_count() - 1}명)")


def start_server_in_background(on_offer=default_on_offer):
    """main.py에서 쓰기 좋게 서버를 별도 스레드로 켠다."""
    t = threading.Thread(target=run_server, args=(on_offer,), daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    run_server()