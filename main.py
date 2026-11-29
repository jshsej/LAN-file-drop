# C 담당 : A의 화면·기기 발견과 B의 HTTP 서버를 연결한다.

# ------ 모듈과 공통 설정 ------
import argparse
import json
import socket
import threading
from contextlib import suppress
from pathlib import Path

import config
import http_server as server
from discovery import Discovery
from http_client import FileClient, validate_offer
from http_common import recv_headers, parse_request
from ui import FileDropUI


# ------ TCP 서버 준비와 종료 ------
class FileServer:
    def __init__(self, client, port=config.HTTP_PORT, host="0.0.0.0", on_offer=None):
        self.client = client
        self.on_offer = on_offer or (lambda offer: False)
        self.running = False
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock.bind((host, port))
            self.sock.listen(16)
            self.sock.settimeout(0.5)
        except OSError:
            self.sock.close()
            raise
        self.port = self.sock.getsockname()[1]

    def start(self):
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def stop(self):
        self.running = False
        self.sock.close()

    # ------ 연결별 작업 스레드 ------
    def _accept_loop(self):
        while self.running:
            try:
                conn, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn, addr), daemon=True).start()

    # ------ GET은 B로, POST는 수락 창으로 연결 ------
    def _handle_client(self, conn, addr):
        with conn:  # 정상 처리와 오류 모두 연결을 정리한다.
            try:
                conn.settimeout(40)
                head, rest = recv_headers(conn)
                if head is None:
                    return
                method, path, _, headers = parse_request(head)
                if method == "GET" and path.startswith("/files/"):
                    file_id = path[len("/files/"):]
                    with self.client._lock:
                        name = self.client.files.get(file_id, {}).get("name", file_id)
                    progress = lambda done, total: self.client.on_progress("send-" + file_id, f"↑ {name}", done, total)
                    server.handle_get_file(conn, path, headers, self.client.share_dir, progress)
                elif method == "POST" and path == "/offer":
                    offer = self._read_offer(conn, headers, rest)
                    accepted = self.on_offer(offer)
                    status = "200 OK" if accepted else "403 Forbidden"
                    server.send_response(conn, status, {"Content-Length": 0, "Connection": "close"})
                    conn.close()  # 오퍼 연결을 먼저 닫고 별도 TCP 연결로 파일을 받는다.
                    if accepted:
                        self.client.receive_file(addr[0], offer["port"], offer)
                else:
                    server.send_error(conn, "404 Not Found")
            except ValueError as error:
                self.client.on_status(f"잘못된 요청: {error}")
                with suppress(OSError):  # 상대가 이미 끊은 경우 추가 송신 오류를 무시한다.
                    server.send_error(conn, "400 Bad Request")
            except OSError as error:
                self.client.on_status(f"HTTP 연결 종료: {error}")

    # ------ JSON 오퍼 본문 읽기 ------
    def _read_offer(self, conn, headers, rest):
        length = int(headers.get("content-length", "0"))
        if not 0 < length <= 64 * 1024 or "transfer-encoding" in headers:
            raise ValueError("잘못된 오퍼 본문 길이입니다.")
        body = rest[:length]
        while len(body) < length:
            chunk = conn.recv(min(config.CHUNK_SIZE, length - len(body)))
            if not chunk:
                raise ValueError("오퍼 본문이 중간에 끊겼습니다.")
            body += chunk
        return validate_offer(json.loads(body.decode("utf-8")))


# ------ 전체 프로그램 실행과 A·B·C 연결 ------
def main():
    parser = argparse.ArgumentParser(description="LAN 파일 드롭을 실행합니다.")
    parser.add_argument("--name", default=socket.gethostname(), help="표시할 기기 이름")
    parser.add_argument("--port", type=int, default=config.HTTP_PORT, help="HTTP 포트")
    parser.add_argument("--ip", help="기기 발견에 사용할 로컬 IPv4 주소")
    parser.add_argument("--download-dir", default="downloads", help="받은 파일 저장 폴더")
    args = parser.parse_args()
    base = Path(__file__).resolve().parent
    client = FileClient(args.name, share_dir=base / config.SHARE_DIR, download_dir=base / args.download_dir)
    http = FileServer(client, args.port)
    client.port = http.port
    discovery = Discovery(args.name, http.port, ip=args.ip)

    def close():
        client.stop()
        http.stop()
        discovery.stop()

    try:
        ui = FileDropUI(args.name, discovery.peers, client.send_file, on_close=close)
        client.on_progress, client.on_status = ui.update_progress, ui.set_status
        http.on_offer = ui.ask_accept
        http.start()
        discovery.start()
        client.resume_pending()
        ui.set_status(f"{discovery.ip}:{http.port} 실행 중 · 저장 위치: {client.download_dir}")
        ui.run()
    finally:
        close()


if __name__ == "__main__":
    main()
