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

HOST = "0.0.0.0" # 이 컴퓨터의 모든 네트워크 카드로 오는 접속을 받습니다.
MAX_OFFER_SIZE = 64 * 1024 # /offer 본문은 최대 64KB까지만 받습니다.
FILE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}") # file_id로 영문, 숫자, _, - 만 1~128글자를 허용합니다.

_files = {}
_files_lock = threading.Lock() # 여러 스레드가 동시에 들어가지 못하게 잠급니다.


def register_file(path): # 보낼 파일을 등록하고 file_id를 반환합니다.
    file_id = uuid.uuid4().hex # 무작위 ID를 만들어 file_id에 넣습니다.
    with _files_lock: # 잠금을 걸고
        _files[file_id] = path # 표에 "이 ID는 이 파일"이라고 적습니다.
    return file_id # ID를 반환합니다.


def lookup_file(file_id): # file_id로 등록된 파일 경로를 찾습니다.
    with _files_lock:
        return _files.get(file_id) # 표에서 찾아 반환합니다.


def send_response(conn, status, headers, body=b""): # HTTP 응답(상태 줄 + 헤더 + 빈 줄 + 본문)을 보냅니다.
    lines = [f"HTTP/1.1 {status}"] # 첫 줄은 상태 줄입니다.
    for name, value in headers.items(): # 헤더를 하나씩 꺼내서
        lines.append(f"{name}: {value}") # "이름: 값" 모양의 줄로 만듭니다.
    head = "\r\n".join(lines) + "\r\n\r\n" # 줄 사이는 \r\n, 헤더 끝은 빈 줄(\r\n\r\n)로 표시합니다.
    conn.sendall(head.encode() + body) # 글자를 바이트로 바꿔 본문과 함께 끝까지 다 보냅니다.


def send_error(conn, status): # 오류 응답을 보냅니다.
    body = f"{status}\n".encode() # 본문에 상태 글자를 그대로 넣습니다.
    send_response(conn, status, {
        "Content-Type": "text/plain", # 본문이 그냥 글자라는 뜻입니다.
        "Content-Length": len(body), # 본문 길이만큼 읽게합니다.
        "Connection": "close", # 응답 후 연결을 닫습니다.
    }, body)


_etag_cache = {} 
_etag_lock = threading.Lock()


def file_etag(file_path): # file_path를 받아 Etag를 돌려줍니다.
    st = os.stat(file_path) # 파일 정보를 가져옵니다.
    key = (os.path.abspath(file_path), st.st_size, st.st_mtime_ns) # 경로, 크기, 수정 시각이 같으면 같은 파일로 봅니다.
    with _etag_lock: # 잠금을 걸고
        if key in _etag_cache: # 이미 계산한 적이 있으면
            return _etag_cache[key] # 저장해 둔 값을 반환합니다.
    digest = hashlib.sha256() # SHA-256 계산기를 만듭니다.
    with open(file_path, "rb") as f: # 파일을 바이트로 엽니다.
        for chunk in iter(lambda: f.read(64 * 1024), b""): # 64KB씩 끝까지 읽으면서
            digest.update(chunk) # 계산기에 넣습니다.
    etag = f'"{digest.hexdigest()}"' # 결과를 "로 감쌉니다
    with _etag_lock:
        _etag_cache[key] = etag # 다음에 쓰려고 저장합니다.
    return etag # ETag를 돌려줍니다.


def handle_get_file(conn, path, headers, share_dir=None, progress=None): # 파일 다운로드 요청을 처리합니다.
    # 결과: 200(전체) / 206(일부) / 416(범위 오류) / 404(파일 없음) / 400(잘못된 요청)
    # share_dir: 파일을 찾을 공유 폴더 (없으면 config의 SHARE_DIR)
    # progress : progress(보낸 바이트, 전체 크기)로 진행률을 알려 줄 함수 (선택)
    file_id = path[len("/files/"):] # "/files/abc123"에서 앞부분을 떼고 "abc123"만 남깁니다.

    # file_id는 uuid4().hex라서 영문·숫자·_- 만 허용한다.
    # ("/", ".." 만 막으면 Windows에서 "C:main.py" 같은 드라이브 경로로 공유 폴더 밖 파일을 읽을 수 있다)
    if not FILE_ID_RE.fullmatch(file_id): # 허용된 글자로만 되어 있지 않으면
        send_error(conn, "400 Bad Request") # 잘못된 요청이라고 답하고
        return # 끝냅니다.

    file_path = lookup_file(file_id) # 먼저 등록된 파일 목록에서 찾아봅니다.
    if file_path is None: # 목록에 없으면
        file_path = os.path.join(share_dir or SHARE_DIR, file_id) # 공유 폴더 안의 "shared/<file_id>" 파일을 씁니다.

    if not os.path.isfile(file_path): # 그 파일이 실제로 없으면
        send_error(conn, "404 Not Found") # 없다고 답하고
        return # 끝냅니다.

    size = os.path.getsize(file_path) # 파일 전체 크기(바이트)를 구합니다.
    etag = file_etag(file_path) # 파일 지문(ETag)을 구합니다.

    range_value = headers.get("range") # 요청에 Range 헤더가 있는지 봅니다. 예) "bytes=1000-"
    # If-Range(RFC 9110 §13.1.5): ETag가 다르면 Range를 무시하고 전체를 200으로 보낸다.
    if_range = headers.get("if-range") # 클라이언트가 기억하는 예전 ETag입니다.
    if range_value and if_range is not None and if_range != etag: # 그 사이 파일이 바뀌었으면
        range_value = None # 이어받기를 취소하고 처음부터 전체를 보냅니다.

    r = parse_range(range_value, size) # Range를 해석해서 보낼 구간을 정합니다.

    if r == "invalid": # 파일 밖의 범위를 요청했으면
        send_response(conn, "416 Range Not Satisfiable", {
            "Content-Range": f"bytes */{size}", # "파일 크기는 이만큼이야"라고 알려 줍니다.
            "Content-Length": 0, # 본문은 없습니다.
            "Connection": "close",
        })
        return # 끝냅니다.

    if r is None: # Range가 없으면
        start, end = 0, size - 1 # 처음부터 끝까지
        status = "200 OK" # 전체를 보냅니다.
    else: # Range가 있으면
        start, end = r # 요청한 구간만
        status = "206 Partial Content" # 일부를 보냅니다.

    length = end - start + 1 # 보낼 바이트 수입니다. (end도 포함하므로 +1)

    resp_headers = {
        "Content-Type": "application/octet-stream", # 그냥 바이트 덩어리(파일)라는 뜻입니다.
        "Content-Length": length, # 이번에 보낼 바이트 수입니다.
        "Accept-Ranges": "bytes", # "이 서버는 Range 요청(이어받기)을 지원해요"라는 뜻입니다.
        "ETag": etag, # 파일 지문을 알려 줍니다. 클라이언트가 이어받을 때 If-Range로 다시 보냅니다.
        "Connection": "close", # 다 보내면 연결을 닫습니다.
    }
    if status.startswith("206"): # 일부만 보낼 때는
        resp_headers["Content-Range"] = f"bytes {start}-{end}/{size}" # 몇 번째 바이트부터 어디까지인지 알려 줍니다.

    send_response(conn, status, resp_headers) # 먼저 헤더만 보냅니다. (본문은 아래에서 나눠 보냄)

    with open(file_path, "rb") as f: # 파일을 바이트로 엽니다.
        f.seek(start) # 보낼 위치로 바로 이동합니다. (이어받기의 핵심)
        remaining = length # 남은 바이트 수를 기억합니다.
        while remaining > 0: # 다 보낼 때까지 반복합니다.
            chunk = f.read(min(64 * 1024, remaining)) # 64KB씩(남은 게 적으면 그만큼만) 읽습니다.
            if not chunk: # 더 읽을 게 없으면 (파일이 줄어든 경우)
                break # 멈춥니다.
            conn.sendall(chunk) # 읽은 조각을 끝까지 다 보냅니다. (send는 일부만 보낼 수 있어 sendall 사용)
            remaining -= len(chunk) # 보낸 만큼 남은 양을 줄입니다.
            if progress: # 진행률 함수가 있으면
                progress(end + 1 - remaining, size) # "지금 몇 바이트까지 보냈어"라고 알려 줍니다.

    name = threading.current_thread().name # 지금 일하는 스레드 이름입니다.
    print(f"[{name}] {status}  bytes {start}-{end}/{size} 전송 완료") # 로그를 찍습니다.


def handle_offer(conn, addr, headers, rest): # 전송 제안을 받아 수락이면 200, 거절이면 403으로 답합니다.
    cl = headers.get("content-length") # 본문 길이 헤더를 봅니다.
    if cl is None: # 길이가 없다면
        send_error(conn, "411 Length Required") # 길이가 필요하다고 답합니다.
        return
    try:
        length = int(cl) # 길이를 숫자로 바꿉니다.
    except ValueError: # 숫자가 아니면
        send_error(conn, "400 Bad Request") # 잘못된 요청이라고 답합니다.
        return
    if length < 0 or length > MAX_OFFER_SIZE: # 음수이거나 64KB보다 크면
        send_error(conn, "413 Content Too Large") # 너무 크다고 답합니다.
        return

    body = recv_body(conn, rest, length) # 본문을 정확히 length 바이트만큼 받습니다.

    try:
        offer = json.loads(body.decode("utf-8")) # 본문을 파이썬 dict로 바꿉니다.
        offer["name"] = str(offer["name"]) # 파일 이름은 글자로
        offer["size"] = int(offer["size"]) # 크기는 숫자로
        offer["file_id"] = str(offer["file_id"]) # 파일 ID는 글자로
        offer["port"] = int(offer["port"]) # 보내는 쪽 HTTP 포트는 숫자로 맞춥니다.
    except (ValueError, KeyError, TypeError): # JSON이 깨졌거나 필요한 값이 없으면
        send_error(conn, "400 Bad Request") # 잘못된 요청이라고 답합니다.
        return

    offer["sender_ip"] = addr[0] # 보낸 사람 IP는 JSON 내용이 아니라 실제 접속한 주소를 씁니다.

    accepted = _on_offer(offer) # 받는 사람에게 물어봅니다. (UI 팝업 → True/False)

    reply = json.dumps({"accepted": accepted}).encode() # 결과를 JSON으로 만듭니다.
    status = "200 OK" if accepted else "403 Forbidden" # 수락이면 200, 거절이면 403입니다.
    send_response(conn, status, {
        "Content-Type": "application/json", # 본문이 JSON이라는 뜻입니다.
        "Content-Length": len(reply), # 본문 길이입니다.
        "Connection": "close",
    }, reply)


def default_on_offer(offer): # UI가 없을 때 쓰는 기본 동작입니다. 로그만 찍고 자동 수락합니다. (테스트용)
    print(f"[offer] {offer['sender_ip']} 가 '{offer['name']}' "
          f"({offer['size']} bytes) 를 보내려 함 → 자동 수락")
    return True

_on_offer = default_on_offer

def handle_client(conn, addr): # 손님 한 명을 처리합니다. 스레드 하나가 이 함수를 맡아서 실행합니다.
    name = threading.current_thread().name # 로그에 쓸 스레드 이름입니다.
    try:
        conn.settimeout(30) # 30초 동안 아무 데이터도 안 오면 기다리지 않고 끊습니다.

        head, rest = recv_headers(conn) # 헤더 끝(\r\n\r\n)까지 받습니다. rest는 함께 딸려온 본문 앞부분입니다.
        if head is None: # 헤더를 다 받기 전에 상대가 끊었으면
            return # 그냥 끝냅니다.
        method, path, version, headers = parse_request(head) # 요청 줄과 헤더를 해석합니다.
        print(f"[{name}] {addr} {method} {path}  Range={headers.get('range')}") # 어떤 요청이 왔는지 로그를 찍습니다.

        if method == "GET" and path.startswith("/files/"): # 파일 다운로드 요청이면
            handle_get_file(conn, path, headers) # 파일을 보냅니다.
        elif method == "POST" and path == "/offer": # 전송 제안이면
            handle_offer(conn, addr, headers, rest) # 수락 여부를 묻고 답합니다.
        else: # 그 밖의 주소면
            send_error(conn, "404 Not Found") # 없는 주소라고 답합니다.

    except ValueError: # 요청 모양이 이상하면 (헤더가 너무 크거나 첫 줄이 깨짐)
        send_error(conn, "400 Bad Request") # 잘못된 요청이라고 답합니다.
    except (ConnectionError, TimeoutError) as e: # 중간에 연결이 끊기거나 시간이 초과되면
        print(f"[{name}] 연결 끊김 또는 시간 초과: {e}") # 로그만 찍습니다. (받는 쪽이 나중에 이어받음)
    finally: # 성공하든 실패하든
        conn.close() # 마지막엔 꼭 연결을 닫습니다.


def run_server(on_offer=default_on_offer): # 서버를 켜고 계속 손님을 받습니다.
    global _on_offer
    _on_offer = on_offer # on_offer = 수락 여부를 물어보는 함수입니다.

    os.makedirs(SHARE_DIR, exist_ok=True) # 공유 폴더가 없으면 만듭니다.
    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM) # IPv4 + TCP 소켓을 만듭니다.
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1) # 서버를 껐다 바로 켜도 같은 포트를 쓸 수 있게 합니다.
    listen_sock.bind((HOST, HTTP_PORT)) # 0.0.0.0:8080 주소에 소켓을 묶습니다.
    listen_sock.listen(16) # 접속 대기를 시작합니다. 최대 16명까지 줄 세워 둡니다.
    print(f"[server] listening on {HOST}:{HTTP_PORT}") # 서버가 켜졌다고 로그를 찍습니다.

    while True: # 서버는 끄기 전까지 계속 손님을 받습니다.
        conn, addr = listen_sock.accept() # 손님이 올 때까지 기다렸다가, 오면 손님 전용 소켓을 받습니다.
        t = threading.Thread(target=handle_client, args=(conn, addr), daemon=True) # 손님 담당 스레드를 만듭니다.
        t.start() # 스레드를 출발시킵니다. 서버는 바로 다음 손님을 받으러 갑니다.
        print(f"[server] {addr} 접속 → {t.name} 배정 (일하는 직원 {threading.active_count() - 1}명)") # 몇 명이 일하는지 로그를 찍습니다.


def start_server_in_background(on_offer=default_on_offer): # main.py에서 쓰기 좋게 서버를 별도 스레드로 켭니다.
    t = threading.Thread(target=run_server, args=(on_offer,), daemon=True) # 서버 전체를 맡을 스레드를 만듭니다.
    t.start() # 출발시킵니다. (UI는 메인 스레드에서 계속 돌 수 있음)
    return t # 만든 스레드를 반환합니다.


if __name__ == "__main__": # 이 파일을 직접 실행했을 때 서버를 켭니다. 
    run_server() 
