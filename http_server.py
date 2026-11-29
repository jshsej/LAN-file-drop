"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 서버 (B: 내 이름)
- TCP 소켓으로 HTTP/1.1 요청을 받아 파일을 보내준다.
- Range 요청(RFC 9110)을 지원해서 끊긴 지점부터 이어받을 수 있다.
- 접속마다 스레드를 하나씩 만들어 여러 명을 동시에 처리한다.
"""
import os
import hashlib
import socket
import threading

from config import HTTP_PORT, SHARE_DIR
from http_common import recv_headers, parse_request, parse_range

HOST = "0.0.0.0"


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


def handle_get_file(conn, path, headers, share_dir=None, on_progress=None):
    """GET /files/<이름> → 200(전체) / 206(일부) / 416(범위 오류) / 404 / 400"""
    file_id = path[len("/files/"):]

    if file_id == "" or "/" in file_id or "\\" in file_id or ".." in file_id or ":" in file_id:
        send_error(conn, "400 Bad Request")
        return

    file_path = os.path.join(share_dir or SHARE_DIR, file_id)  # C의 공유 폴더도 같은 GET 처리로 사용한다.
    if not os.path.isfile(file_path):
        send_error(conn, "404 Not Found")
        return

    size = os.path.getsize(file_path)

    digest = hashlib.sha256()  # 파일 내용이 바뀌면 ETag도 바뀌도록 한다.
    with open(file_path, "rb") as source:  # 메모리 사용량을 청크 크기로 제한한다.
        while True:  # 원본 전체의 식별자를 계산한다.
            chunk = source.read(64 * 1024)  # 큰 파일도 나누어 읽는다.
            if not chunk:  # 파일 끝에 도달하면 마친다.
                break  # 해시 계산을 종료한다.
            digest.update(chunk)  # 읽은 바이트를 식별자에 반영한다.
    etag = f'"{digest.hexdigest()}"'  # If-Range에서 사용할 강한 ETag를 만든다.
    if headers.get("if-range") and headers["if-range"] != etag:  # 원본이 달라진 경우를 확인한다.
        headers = dict(headers)  # 호출자가 가진 헤더를 바꾸지 않는다.
        headers.pop("range", None)  # Range를 무시하여 전체를 200으로 다시 보낸다.

    r = parse_range(headers.get("range"), size)

    if r == "invalid":
        send_response(conn, "416 Range Not Satisfiable", {
            "Content-Range": f"bytes */{size}",
            "ETag": etag,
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
        "Connection": "close",
        "ETag": etag,
    }
    if status.startswith("206"):
        resp_headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    send_response(conn, status, resp_headers)
    if on_progress:  # 독립 실행은 유지하면서 C의 UI 진행률을 연결한다.
        on_progress(start, size)  # 이어받기의 시작 위치를 표시한다.

    with open(file_path, "rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            chunk = f.read(min(64 * 1024, remaining))
            if not chunk:
                break
            conn.sendall(chunk)
            remaining -= len(chunk)
            if on_progress:  # 실제 전송한 바이트 수만 UI에 전달한다.
                on_progress(start + length - remaining, size)  # 남은 양으로 전체 진행률을 계산한다.

    name = threading.current_thread().name
    print(f"[{name}] {status}  bytes {start}-{end}/{size} 전송 완료")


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
        else:
            send_error(conn, "404 Not Found")

    except ValueError:
        send_error(conn, "400 Bad Request")
    except (ConnectionError, TimeoutError) as e:
        print(f"[{name}] 연결 끊김 또는 시간 초과: {e}")
    finally:
        conn.close()


def main():
    os.makedirs(SHARE_DIR, exist_ok=True)
    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind((HOST, HTTP_PORT))
    listen_sock.listen(16)
    print(f"[server] listening on {HOST}:{HTTP_PORT}")

    while True:
        conn, addr = listen_sock.accept()
        t = threading.Thread(
            target=handle_client,
            args=(conn, addr),
            daemon=True,
        )
        t.start()
        print(f"[server] {addr} 접속 → {t.name} 배정 (일하는 직원 {threading.active_count() - 1}명)")


if __name__ == "__main__":
    main()
