"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 서버 (B: 내 이름)
- TCP 소켓으로 HTTP/1.1 요청을 받아 파일을 보내준다.
"""
import socket

from config import HTTP_PORT    # 공통 설정에서 포트 번호 8080 가져오기

HOST = "0.0.0.0"   # 이 컴퓨터로 오는 모든 접속 받기


def main():
    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind((HOST, HTTP_PORT))
    listen_sock.listen(16)
    print(f"[server] listening on {HOST}:{HTTP_PORT}")

    while True:
        conn, addr = listen_sock.accept()
        print(f"[server] connection from {addr}")

        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        print(data.decode(errors="replace"))

        body = b"hello from B server\n"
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