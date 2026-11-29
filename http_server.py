"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 서버 (B: 내 이름)
- TCP 소켓으로 HTTP/1.1 요청을 받아 파일을 보내준다.
- Range 요청(RFC 9110)을 지원해서 끊긴 지점부터 이어받을 수 있다.
"""
import os
import socket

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


def handle_get_file(conn, path, headers):
    """GET /files/<이름> → 200(전체) / 206(일부) / 416(범위 오류) / 404 / 400"""
    file_id = path[len("/files/"):]

    if file_id == "" or "/" in file_id or "\\" in file_id or ".." in file_id:
        send_error(conn, "400 Bad Request")
        return

    file_path = os.path.join(SHARE_DIR, file_id)
    if not os.path.isfile(file_path):
        send_error(conn, "404 Not Found")
        return

    size = os.path.getsize(file_path)

    # --- 4단계: Range 헤더 보고 보낼 구간 정하기 ---
    r = parse_range(headers.get("range"), size)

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

    print(f"[server] {status}  bytes {start}-{end}/{size} 전송 완료")


def main():
    os.makedirs(SHARE_DIR, exist_ok=True)
    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind((HOST, HTTP_PORT))
    listen_sock.listen(16)
    print(f"[server] listening on {HOST}:{HTTP_PORT}")

    while True:
        conn, addr = listen_sock.accept()
        print(f"[server] connection from {addr}")

        head, rest = recv_headers(conn)
        if head is None:
            conn.close()
            continue
        method, path, version, headers = parse_request(head)
        print(f"[server] {method} {path}  Range={headers.get('range')}")

        try:
            if method == "GET" and path.startswith("/files/"):
                handle_get_file(conn, path, headers)
            else:
                send_error(conn, "404 Not Found")
        except ConnectionError as e:
            print(f"[server] 전송 중 연결 끊김: {e}")
        finally:
            conn.close()


if __name__ == "__main__":
    main()