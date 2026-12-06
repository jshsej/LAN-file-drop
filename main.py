# main.py 담당(김인하) : A의 화면·기기 발견과 B의 HTTP 서버를 연결하는 파일

# ------ <라이브러리 및 다른 파일에 정의된 함수 가져와 사용> ------
import argparse   # --name, --port 같은 옵션 해석을 위해 argparse 사용
import json     # HTTP 본문 json 데이터 처리
import socket    # TCP 소켓 제작
import threading     # 접속 대기, 각 연결 처리를 별도 thread에서 실행
from contextlib import suppress   # 지정 오류를 무시하기 위함. 
from pathlib import Path    

import config    # HTTP 포트, 공유 폴더 등 공통 설정 불러오기
import http_server as server    # HTTP 함수 처리를 위함.
from discovery import Discovery    # UDP 기기 발견 기능 사용을 위함.
from http_client import FileClient, validate_offer    # 파일 송수신 클래스와 offer 정보 검사를 위함.
from http_common import recv_headers, parse_request   # HTTP 헤더 수신 함수, request 해석 함수 사용을 위함.
from ui import FileDropUI    # 보광이가 Tkinter로 제작한 ui를 사용하기 위함. 


# ------ <TCP 서버 관련> ------
class FileServer:  # FileServer 클래스 정의(TCP 서버 소켓과 연결 처리 기능을 묶기 위함.)
    def __init__(self, client, port=config.HTTP_PORT, host="0.0.0.0", on_offer=None):
        self.client = client     # 수락한 파일의 다운로드 및 진행률 처리 연결을 위해 FileClient 객체 저장
        self.on_offer = on_offer or (lambda offer: False)   # 수락 함수 저장. 만약 연결이 안되어 있으면 False를 반환하도록 작성
        self.running = False     # TCP 접속 상태는 False로 기본 저장
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)    # AF_INET를 사용해서 IPv4 소켓임을 알려줌. SOCK_STREAM을 사용해 TCP를 사용하도록 함.
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)    # 서버 재시작 시 주소와 포트를 재사용할 수 있도록 SO_REUSEADDR 옵션을 사용한다.
            self.sock.bind((host, port))      # 서버 소켓을 지정한 로컬 주소와 HTTP 포트에 연결
            self.sock.listen(16)      # 서버를 접속 상태로 변경
            self.sock.settimeout(0.5)    # 접속이 없어도 0.5초마다 종료 상태를 확인한다.
        except OSError:
            self.sock.close()   # 운영체제 오류 발생 시 소켓을 닫는다.
            raise
        self.port = self.sock.getsockname()[1]   # 소켓에 실제로 배정된 포트를 저장

    def start(self):    # TCP 접속 대기 작업 시작 함수
        self.running = True     # 실행 상태 True로 바꾸기
        threading.Thread(target=self._accept_loop, daemon=True).start()   # main thread가 멈추지 않도록 한다.

    def stop(self):    # TCP 접속 종료
        self.running = False  # 실행 상태를 False로 변경
        self.sock.close()   # 소켓을 닫고 포트를 해제한다.

    # ------ <연결 관련 포트 번호 및 주소 받아 연결> ------
    def _accept_loop(self):   # 새 TCP 연결 반복해서 받는 함수 정의
        while self.running:   # TCP 접속 상태가 True인 동안
            try:
                conn, addr = self.sock.accept()   # 접속을 수락하고 해당 상대와 통신할 새 소켓 conn(통신 소켓)와 상대 주소인 addr을 얻는다.
            except socket.timeout:   # 시간 초과가 발생한 경우 처리
                continue
            except OSError:   # 소켓 오류 처리
                break
            threading.Thread(target=self._handle_client, args=(conn, addr), daemon=True).start()   # 수락한 연결을 처리하는 새 thread를 만들고 conn과 addr을 handle_client로 전달

    # ------ <GET은 B로, POST는 수락 창으로 연결> ------
    def _handle_client(self, conn, addr):    # 접속한 client의 HTTP 요청 처리 함수
        with conn:  # 정상 처리, 오류 등 어떤 경로로 끝나도 자동으로 통신 소켓을 닫도록 with 사용
            try:
                conn.settimeout(40)      # 소켓 작업 대기 시간 40초
                head, rest = recv_headers(conn)    # HTTP 헤더를 읽기
                if head is None:    # 상대가 HTTP 헤더를 보내기 전에 연결을 끊었는지 확인
                    return
                method, path, _, headers = parse_request(head)   # 헤더를 method, 요청 경로 등으로 나눠서 필요한 값만 변수에 저장
                if method == "GET" and path.startswith("/files/"):    # GET /files/ ... 형식의 요청인지 확인
                    file_id = path[len("/files/"):]     # 요청에서 /files/ 부분을 제외하여 id를 획득
                    with self.client._lock:      # 다른 송신 thread가 파일 정보를 변경하는 동안 안전한 조회를 위해 잠금
                        name = self.client.files.get(file_id, {}).get("name", file_id)  # file id에 등록된 원래 이름을 조회, 없는 경우 표시 이름을 file_id로 하도록 함.
                    progress = lambda done, total: self.client.on_progress("send-" + file_id, f"↑ {name}", done, total)     # B가 전송하는 전송량을 A의 진행률 함수에 mapping 진행.  send-file_id를 통해 송신 진행률을 알 수 있다.
                    server.handle_get_file(conn, path, headers, self.client.share_dir, progress)    # GET 처리 함수에 소켓, 경로, 요펑 헤더, 진행률 등을 전닳하여 실제 파일을 보내도록 한다.
                elif method == "POST" and path == "/offer":    # 파일 전송인 POST 요청인지 확인
                    offer = self._read_offer(conn, headers, rest)    # JSON 본문 검사 후 파일 형식을 확인함.
                    accepted = self.on_offer(offer)    # 앞서 클래스에서 정의한 함수를 호출해 사용자에게 파일을 받을지 묻고 결과를 저장
                    status = "200 OK" if accepted else "403 Forbidden"    # 사용자가 수락하는 경우 OK, 거절하는 경우 403을 상태로 선택
                    server.send_response(conn, status, {"Content-Length": 0, "Connection": "close"})    # 수락/거절 응답을 보내고, HTTP connection을 close로 할 것임을 알린다.
                    conn.close()  # 오퍼 연결을 먼저 닫고 별도 TCP 연결로 파일을 받는다.
                    if accepted:    # 사용자가 파일 수신을 허용 했는지 먼저 확인
                        self.client.receive_file(addr[0], offer["port"], offer)   # 실제 송신자 IP, 송신자의 HTTP 서버 포트를 활용해 파일 다운로드 시작
                else:
                    server.send_error(conn, "404 Not Found")    # 지원하지 않는 요청은 404를 띄우도록 한다.
            except ValueError as error:    # ValueError를 처리한다.
                self.client.on_status(f"잘못된 요청: {error}")
                with suppress(OSError):  # 상대가 이미 연결을 끊은 경우 OSError를 무시한다.
                    server.send_error(conn, "400 Bad Request")   # OSError 대신 400 을 응답한다.
            except OSError as error:     # 연결 끊김, 시간 초과 등의 소켓 오류를 처리한다.
                self.client.on_status(f"HTTP 연결 종료: {error}")

    # ------ <Json 본문 처리> ------
    def _read_offer(self, conn, headers, rest):    # JSON 본문 검사 후 검사한 정보를 반환하는 함수
        length = int(headers.get("content-length", "0"))    # Content-length 값을 정수로 읽고, 헤더가 없는 경우 길이를 0으로 반환
        if not 0 < length <= 64 * 1024 or "transfer-encoding" in headers:    # 본문의 길이를 확인하고 지원하지 않는 방식은 거정한다.
            raise ValueError("잘못된 오퍼 본문 길이입니다.")
        body = rest[:length]    # 본문 byte를 필요한 길이만큼 사용
        while len(body) < length:    # 본문을 Content-length 길이만큼 받을 수 있을 때까지 반복
            chunk = conn.recv(min(config.CHUNK_SIZE, length - len(body)))   # chunk의 크기와 남은 본문 길이 중 더 작은 값을 추가로 수신한다.
            if not chunk:   # 본문이 남은 도중에 상대가 연결을 끊었는지 확인한다.
                raise ValueError("오퍼 본문이 중간에 끊겼습니다.")
            body += chunk   # 추가로 받은 byte는 기존 본문 뒤에 붙인다.
        return validate_offer(json.loads(body.decode("utf-8")))   # 본문을 UTF-8과 Python 자료로 변환한다. 이후 validate_offer 함수를 사용해 파일 id, 이름, 크기 등을 검사해 dict를 반환한다.


# ------ <전체 프로그램 실행> ------
def main():
    parser = argparse.ArgumentParser(description="LAN 파일 드롭을 실행합니다.")    # 실행 옵션을 해석하고 도움말을 제공하는 객체를 만든다.
    parser.add_argument("--name", default=socket.gethostname(), help="표시할 기기 이름")    # 표시할 기기의 이름을 입력 받는다. 생략하는 경우 host 이름을 사용한다.
    parser.add_argument("--port", type=int, default=config.HTTP_PORT, help="HTTP 포트")    # HTTP 포트를 정수로 입력 받는다. 생략하면 기본값 8080을 서용한다.
    parser.add_argument("--ip", help="기기 발견에 사용할 로컬 IPv4 주소")      # UDP로 기기 발견 시 자신의 로컬 IPv4 주소를 선택할 수 있도록 한다.
    parser.add_argument("--download-dir", default="downloads", help="받은 파일 저장 폴더")    # 받은 파일을 저장할 폴더의 이름을 입력 받는다.
    args = parser.parse_args()     # 명령행 옵션을 해석하여 args에 저장
    base = Path(__file__).resolve().parent   # main.py가 있는 프로젝트 폴더를 기쥰 경로로 정한다.
    client = FileClient(args.name, share_dir=base / config.SHARE_DIR, download_dir=base / args.download_dir)   # http_client에서 정의한 클래스 객페를 만들고 공유 폴더와 다운로드 폴더를 프로젝트 경로에 연결한다.
    http = FileServer(client, args.port)     # 	지정한 HTTP 포트로 TCP 서버 객체를 만들고 바인딩과 접속 대기를 준비한다.
    client.port = http.port    # TCP 서버에 실제로 배정된 포트를 클라이언트에 저장헤, 오퍼에 올바른 서버 포트를 넣도록 한다.
    discovery = Discovery(args.name, http.port, ip=args.ip)    # 기기 이름, 실제 HTTP 포트, 선택한 로컬 IP를 이용해 UDP 기기 발견 객체를 만든다.

    def close():   # UI 종료나 예외처리를 통한 종료에서 사용할 정리 함수
        client.stop()    # 클라이언트에 종료 신호를 보내 새 수신 및 재접속을 중단하도록 한다.
        http.stop()     #  TCP 서버의 새 접속 대기를 중단하고 대기 소켓을 닫는다.
        discovery.stop()   # UDP 기기 발견을 종료

    try:
        ui = FileDropUI(args.name, discovery.peers, client.send_file, on_close=close)    # UI 객체를 만들고 기기 목록 조회, 파일 보내기, 창 닫기에 각각의 변수(혹은 객체)를 연결한다.
        client.on_progress, client.on_status = ui.update_progress, ui.set_status    # 진행률을 update_progress와 set_status에 연결한다.
        http.on_offer = ui.ask_accept   # 	HTTP 서버의 수락 판단 함수를 A의 수락 창 함수인 ui.ask_accept에 연결한다.
        http.start()    # HTTP 접속을 받기 시작한다.
        discovery.start()   # UDP 기기 발견을 시작하도록 한다.
        client.resume_pending()     # 	이전에 수락했지만 완료하지 못한 다운로드의 json 정보를 읽어 이어받기를 시작한다.
        ui.set_status(f"{discovery.ip}:{http.port} 실행 중 · 저장 위치: {client.download_dir}")    # 자신의 IP, 실제 HTTP 포트, 다운로드 저장 위치를 UI 상태 표시줄에 전달한다.
        ui.run()    # 화면과 사용자의 입력을 처리한다.
    finally:
        close()


if __name__ == "__main__":
    main()
