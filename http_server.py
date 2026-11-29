"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 서버
- TCP 소켓으로 HTTP/1.1 요청을 받아 파일을 보내준다.
"""
import socket

from config import HTTP_PORT
from http_common import recv_headers, parse_request   # 2단계: 내가 만든 도구

HOST = "0.0.0.0"


def main():
    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind((HOST, HTTP_PORT))
    listen_sock.listen(16)
    print(f"[server] listening on {HOST}:{HTTP_PORT}")

    while True:
        conn, addr = listen_sock.accept()
        print(f"[server] connection from {addr}")

        # --- 2단계: 요청을 받아서 잘라 읽기 ---
        head, rest = recv_headers(conn)
        if head is None:               # 요청 없이 연결이 끊김 → 닫고 다음 손님
            conn.close()
            continue
        method, path, version, headers = parse_request(head)
        print(f"[server] 메서드={method}  경로={path}  버전={version}")
        print(f"[server] Range 헤더={headers.get('range')}")
        # ------------------------------------

        body = f"you asked for {path}\n".encode()   # 요청한 경로를 그대로 돌려줌
        header = (
            "HTTP/1.1 200 OK\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Content-Type: text/plain\r\n"
            "Connection: close\r\n"
            "\r\n"
        )
        conn.sendall(header.encode() + body)
        conn.close()


if __name__ == "__main__":
    main()