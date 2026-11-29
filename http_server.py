"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 서버 (B: 내 이름)
- TCP 소켓으로 HTTP/1.1 요청을 받아 파일을 보내준다.
"""
import os
import socket

from config import HTTP_PORT, SHARE_DIR
from http_common import recv_headers, parse_request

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


def handle_get_file(conn, path):
    """GET /files/<이름> → 파일이 있으면 200 + 내용, 없으면 404"""
    file_id = path[len("/files/"):]

    # 보안: "../" 같은 걸로 shared 폴더 밖의 파일을 못 가져가게 막기
    if file_id == "" or "/" in file_id or "\\" in file_id or ".." in file_id:
        send_error(conn, "400 Bad Request")
        return

    file_path = os.path.join(SHARE_DIR, file_id)
    if not os.path.isfile(file_path):
        send_error(conn, "404 Not Found")
        return

    size = os.path.getsize(file_path)
    send_response(conn, "200 OK", {
        "Content-Type": "application/octet-stream",
        "Content-Length": size,
        "Connection": "close",
    })

    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(64 * 1024)
            if not chunk:
                break
            conn.sendall(chunk)


def main():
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

        # --- 3단계: 요청에 따라 처리 나누기 (라우팅) ---
        if method == "GET" and path.startswith("/files/"):
            handle_get_file(conn, path)
        else:
            send_error(conn, "404 Not Found")
        conn.close()


if __name__ == "__main__":
    main()