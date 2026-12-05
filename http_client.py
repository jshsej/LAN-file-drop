# http_client.py 담당(김인하) : TCP 연결로 HTTP 요청 전달, 파일 다운로드, 이어 받기, 무결성 검사 수행하는 파일이며 송신쪽, 수신쪽 둘 다 사용

# ------ <라이브러리 가져다 사용> ------
import hashlib   # 파일 내용 SHA-256 값 계산을 위해 사용
import json    # JSON 변환 및 json 파일 읽기 위해 사용
import re   # 파일 ID, 이름, HTTP 범위의 형식 검사를 위해 사용
import shutil   # 선택한 원본 파일을 공유 폴더에 복사하기 위해 사용
import socket   # TCP 연결 및 HTTP 데이터 송수신 처리를 위해 사용
import threading   # 작업 스레드, 종료 신호를 사용하기 위해 사용
import uuid   # 파일마다 고유한 id 부여를 위해 사용
from pathlib import Path   # 운영체제에 상관 없이 파일 및 폴더 경로 처리를 위해 사용

from config import CHUNK_SIZE, HTTP_PORT, SHARE_DIR    # config 설정에서 chunk size, 기본 http port, 공유 폴더를 가져온다.
from http_common import recv_headers, parse_request as parse_headers   # HTTP 헤더 수신 함수를 가져오기 위해 사용

TIMEOUT = 10   # TCP 연결 및 송수신 작업의 기본 대기 시간은 10초
OFFER_TIMEOUT = 40  # 사용자가 수락 창에 응답할 시간을 확보하기 위해 대기 시간은 40초로 설정
MAX_RETRIES = 5    # 다운로드 연결 재시도 횟수를 최대 5번으로 설정
RETRY_DELAY = 1    # 연결 실패 후 다음 시도까지 기다릴 시간

# ------ <파일 검사와 복구 정보 저장> ------
def file_sha256(path):   # 파일의 sha-256을 계산하는 함수
    digest = hashlib.sha256()    # 파일 내용을 차례로 반영할 sha-256 계산 객체 제작
    with open(path, "rb") as file:   # binary 읽기 모드로 읽기
        while True:
            chunk = file.read(CHUNK_SIZE)  # 파일을 chunk 크기만큼 나눠서 메모리에 올리기
            if not chunk:   # 읽을 chunk가 없으면 반복 종료 (파일 끝에 도달한 것이므로)
                break
            digest.update(chunk)   # 읽은 chunk를 해시 계산에 이어서 반영
    return digest.hexdigest()    # 최종 계산 결과를 반환 (즉, 파일 전체 내용의 해시를 계산함.)


def validate_offer(offer):   # 오퍼 정보가 파일 저장 및 다운로드에 사용할 수 있는 형식인지 검사하는 함수
    if not isinstance(offer, dict):    # 오퍼가 dictionary 형태인지 확인하고 아닌 경우 오류 처리
        raise ValueError("오퍼는 JSON 객체여야 합니다.")
    file_id, name = offer.get("file_id"), offer.get("name")   # 오퍼에서 file id, 원래 파일 이름을 읽기
    size, digest, port = offer.get("size"), offer.get("sha256"), offer.get("port")   # 오퍼에서 파일 크기, sha-256, 송신자의 HTTP 포트를 읽음
    if not isinstance(file_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", file_id):   # 파일 ID의 형식 검사
        raise ValueError("잘못된 파일 ID입니다.")
    if not isinstance(name, str) or name in (".", "..") or not re.fullmatch(r'[^/\\\x00-\x1f<>:"|?*]+', name):  # 파일 이름 형식 검사
        raise ValueError("잘못된 파일 이름입니다.")
    reserved = re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".")[0], re.I)  # 확장자의 앞부분이 Windows 예약 장치 이름인지 검사
    if name.rstrip(" .") != name or reserved:    # 일반 파일 이름으로 사용할 수 없는 이름은 오류 발생
        raise ValueError("사용할 수 없는 파일 이름입니다.")
    if type(size) is not int or size < 0 or type(port) is not int or not 1 <= port <= 65535:   # 파일 크기나 포트가 잘못 되었는지 검사
        raise ValueError("잘못된 파일 크기 또는 HTTP 포트입니다.")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):   # 예상한 sha-256이 16진수 문자열인지 검사
        raise ValueError("잘못된 SHA-256 값입니다.")
    return dict(offer, sha256=digest.lower())   # 오퍼 복사 후 sha-256 문자열을 소문자로 바꿔 반환


def save_state(path, state):   # 이어 받기에 필요한 정보를 저장하는 함수
    temp = path.with_name(path.name + ".tmp")   # 임시 저장 경로
    temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")  # 복구 정보를 json 문자열로 바꿔 저장
    temp.replace(path)  # 임시 파일로 기존 json 파일 교체


# ------ <TCP 연결과 HTTP 요청> ------
def request(ip, port, method, path, body=b"", headers=None, timeout=TIMEOUT):   # HTTP 요청 보내는 함수
    conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)   # TCP 소켓 생성
    try:
        conn.settimeout(timeout)   # 소켓 연결 및 송수신 작업에 대기 시간 적용
        conn.connect((ip, port))   # 상대의 HTTP 서버 IP와 포트로 TCP 연결 시작
        fields = {"Host": f"{ip}:{port}", "Content-Length": str(len(body)), "Connection": "close"}  # 대상 서버 주소, 요청 바이트 수, 연결 종료 방식을 HTTP 헤더로 만든다.
        fields.update(headers or {})   # 호출한 곳에서 전달한 Range, If-Range, Content-Type 등의 추가 헤더를 합친다.
        head = f"{method} {path} HTTP/1.1\r\n"  # 메서드·요청 경로·HTTP 버전으로 요청의 시작 줄 제작
        head += "".join(f"{key}: {value}\r\n" for key, value in fields.items())  # 각 헤더를 이름 : 값 형식으로 제작
        conn.sendall((head + "\r\n").encode("ascii") + body)   # 헤더 끝에 빈줄 추가 후 ASCII 헤더 바이트와 본문 바이트를 합쳐 전송한다.
        head, rest = recv_headers(conn)  # 응답 헤더를 읽고 수신된 본문 앞부분도 보관한다.
        if head is None:
            raise ConnectionError("HTTP 응답 전에 연결이 끊겼습니다.")   # 연결이 끊긴 경우
        version, status, _, fields = parse_headers(head)  # parser로 HTTP 버전, 상태 코드, 응답 헤더를 받아 사용
        if version not in ("HTTP/1.0", "HTTP/1.1") or any(":" not in line for line in head.split("\r\n")[1:]):
            raise ValueError("잘못된 HTTP 응답입니다.")   # 지원 HTTP 버전인지 확인
        return conn, int(status), fields, rest   # 연결 소켓, 상태 코드(정수로), 응답 헤더, 미리 받은 본문을 호출한 곳에 반환
    except Exception:  # 예외 처리
        conn.close()
        raise


# ------ <클라이언트 상태와 UI 연결> ------
class FileClient:   # 오퍼 전송, 파일 다운로드, 이어 받기를 관리하는 클래스
    def __init__(self, name, port=HTTP_PORT, share_dir=SHARE_DIR, download_dir="downloads",
                 on_progress=None, on_status=None):
        self.name, self.port = name, port   # 이 기기의 이름, 보낼 HTTP 포트 저장
        self.share_dir, self.download_dir = Path(share_dir), Path(download_dir)   # 공유 폴더 및 다운로드 폴더의 경로 저장
        for folder in (self.share_dir, self.download_dir):   # 공유 폴더와 다운로드 폴더 차례로 준비
            folder.mkdir(parents=True, exist_ok=True)   # 필요한 상위 폴더 제작
        self.on_progress = on_progress or (lambda *args: None)   # 진행률 저장
        self.on_status = on_status or print   # 상태 표시 저장
        self.files = {}  # 송신 파일 ID에 원래 파일 이름 등 정보를 연결할 dictionary
        self.stopped = threading.Event()   # 프로그램 종료를 다른 작업 thread에게 알리는 역할
        self._lock, self._active = threading.Lock(), set()   # 공유 정보의 동시 변경을 막는 잠금 및 현재 다운로드 중인 파일 ID 집합 제작

    # ------ <파일 준비와 오퍼 전송> ------
    def send_file(self, peer, path):   # 파일 전송 함수
        path, file_id = Path(path), uuid.uuid4().hex   # 파일 경로 저장 및 고유 파일 ID 제작
        shared = self.share_dir / file_id   # 공유 폴더 안에서 전송용 복사본 경로 제작
        self.on_status(f"{path.name} 전송 준비 중...") 
        shutil.copyfile(path, shared)  # 선택한 파일을 공유 폴더에 복사해 이후 원본을 편집해도 전송용 복사본에 영향을 주지 않도록 한다.
        offer = validate_offer({"from": self.name, "name": path.name, "size": shared.stat().st_size,
                                "sha256": file_sha256(shared), "file_id": file_id, "port": self.port})     # 오퍼 형식 검사
        with self._lock:    # 다른 thread가 파일 정보를 조회하는 동안 잠금
            self.files[file_id] = offer   # 파일 id에 오퍼 연결  ---> 송신 진행률에서 파일의 원래 이름 표시 가능
        body = json.dumps(offer, ensure_ascii=False).encode("utf-8")   # 한글이 깨지지 않게 UTF-8 적용
        conn, status, _, _ = request(peer["ip"], peer["port"], "POST", "/offer", body,
                                    {"Content-Type": "application/json"}, OFFER_TIMEOUT)   # 상대 기기의 HTTP 서버로 Post / offer 요청 전송
        conn.close()    # TCP 연결 닫기
        if status == 403:   # 403인 경우 처리
            self.on_status(f"{peer['name']}님이 {path.name} 받기를 거절했습니다.")
            return False
        if status != 200:   # HTTp 200 이외의 상태 코드 처리
            raise ValueError(f"오퍼 요청 실패: HTTP {status}")
        self.on_status(f"{peer['name']}님이 수락했습니다. 상대가 파일을 내려받습니다.")
        return True

    # ------ <수신할 파일 및 이전 복구 정보 준비> ------
    def receive_file(self, ip, port, offer):   # 파일을 다운로드 하는 함수
        offer = validate_offer(offer)   # 오퍼 검사
        file_id, name, size = offer["file_id"], offer["name"], offer["size"]   # 파일 id, 파일의 원래 이름, 전체 크기 저장
        with self._lock:
            if file_id in self._active:  # 동일한 파일 id를 이미 다른 스레드가 다운로드 중인지 확인
                return None
            self._active.add(file_id)   # 현재 파일을 다운로드 목록에 추가
        part = self.download_dir / f"{file_id}.part"   # 검증 전의 파일 내용을 저장할 파일 경로 만들기
        meta = part.with_suffix(".part.json")    # 이어 받기 정보를 저장할 json 파일 만들기
        try:
            state = dict(offer, ip=ip, port=port, etag="")   # 오퍼에 실제 송신자 ip, port, etag를 추가해 현재 복구 정보 만들기
            if meta.exists():   # 이전 연결에서 저장한 복구 파일이 있는지 확인
                saved = json.loads(meta.read_text(encoding="utf-8"))
                same_file = isinstance(saved, dict) and all(saved.get(k) == offer[k] for k in ("file_id", "sha256", "size"))
                if same_file:   # 저장된 정보가 같은 파일인 경우 이전 응답에서 저장한 etag를 이어 받기에 사용한다.
                    state["etag"] = saved.get("etag", "")
            save_state(meta, state)   # 연결 시도 전에 복구 정보를 저장한다.  --> 접속 실패나 재실행 후에도 다시 시도 가능
            for attempt in range(MAX_RETRIES):   # 최대 시도 횟수만큼 다운로드 연결 시도
                if self.stopped.is_set():   # 프로그램 종료 신호가 설정 되었는지 확인
                    return None
                try: 
                    self._download(ip, port, offer, part, meta, state)  # part 크기부터 HTTP 요청 및 파일 수신 수행
                    break
                except OSError as error:   # OSError가 발생한 경우
                    if attempt == MAX_RETRIES - 1:    # 최대 시도 횟수를 벗어났는지 확인
                        raise
                    self.on_status(f"연결 중단: {error} · {RETRY_DELAY}초 후 이어받기")   # 연결 중단 발생 시 언제부터 다시 이어 받을지 알리기
                    if self.stopped.wait(RETRY_DELAY):
                        return None

            # ------ <파일 검증 및 완료 처리 수행> ------
            self.on_status(f"{name} SHA-256 검사 중...")   # 다운로드한 파일의 sha-256 검사
            if part.stat().st_size != size or file_sha256(part) != offer["sha256"]:
                raise ValueError("SHA-256 불일치: 원본 변경 또는 손상입니다. 다시 전송을 요청하세요.")   # 검사에서 잘못된 부분을 찾은 경우 파일을 저장하지 않고 오류를 발생하도록 한다.
            with self._lock:   # 다른 스레드가 이 작업을 하지 않도록 잠금
                target, count = self.download_dir / name, 1   # 원래 파일 이름으로 저장할 경로 제작
                original = target
                while target.exists():  # 파일 이름이 이미 있으면 원래 이름 뒤에 (1), (2)를 붙인다.
                    target = original.with_stem(f"{original.stem} ({count})")
                    count += 1
                part.rename(target)   # 파일 이름 변경
            meta.unlink(missing_ok=True)    # 완료된 파일의 복구정보 json 제거
            self.on_progress(file_id, f"↓ {name}", size, size)   # 파일 받기 완료 정보를 UI에 전달
            self.on_status(f"수신 완료 · SHA-256 일치: {target}")
            return target   # 완성 파일이 저장된 경로 반환
        except (OSError, ValueError) as error:   # 에러 처리
            self.on_status(f"수신 실패: {error} (.part와 복구 정보는 보존함)")
            return None
        finally:
            with self._lock:   # 파일 보내기가 완료 되었으니 현재 다운로드 목록 변경
                self._active.discard(file_id)   # 목록에서 file id 제거

    # ------ <이어 받을 위치 정하기 & GET 요청 보내기> ------
    def _download(self, ip, port, offer, part, meta, state):   # TCP 연결로 파일의 남은 내용을 받는 함수
        file_id, name, size = offer["file_id"], offer["name"], offer["size"]   # 요청에 사용할 파일 id, 이름, 전체 크기 읽기
        offset = part.stat().st_size if part.exists() else 0   # part가 이미 있으면 실제 저장된 크기를 이어 받기 위치로 사용
        if part.exists() and offset == size and file_sha256(part) == offer["sha256"]:
            return  # 파일을 모두 받고 종료된 경우 네트워크 재수신 생략
        etag = state.get("etag", "")   # 이전 응답에서 보관한 etag 읽기
        strong_etag = isinstance(etag, str) and re.fullmatch(r'"[\x21\x23-\x7e]*"', etag)   # etag 형식 검사
        if offset >= size or not strong_etag:
            offset = 0  # 이어 붙이기 불가능한 임시 내용은 처음부터 받도록 위치를 0으로 설정
        headers = {"Range": f"bytes={offset}-"} if size else {}   # 파일 크기가 0보다 크면 해당 위치부터 요청할 range 헤더 제작, 빈 파일에는 range를 넣지 않는다.
        if offset:   # 처음부터 받는 요청이 아닌 이어 받는 요청인지 확인
            headers["If-Range"] = etag   # 이전 etag를 If-range에 넣어 원본의 남은 구간만 요청
        conn, status, fields, rest = request(ip, port, "GET", f"/files/{file_id}", headers=headers)   # 송신자 파일 서버에 새 TCP 연결 만들고 GET 요청 보내기
        try:
            # ------ <응답 상태 및 파일 범위 검사> ------
            length = int(fields.get("content-length", "-1"))   # HTTP 응답 본문의 content-length를 읽기
            if "transfer-encoding" in fields or length < 0:
                raise ValueError("Content-Length가 있는 응답이 필요합니다.")   # content-length 관련 처리
            if status == 200:   # 서버가 200을 보냈는지 확인
                offset = 0  # 전체 파일을 기존 내용 뒤에 붙이지 않도록 저장 위치를 0으로 변경
                if length != size:
                    raise ValueError("원본 크기가 변경되었습니다. 다시 전송을 요청하세요.")   # 원본 크기가 다른 경우 오류 처리
            elif status == 206:   # 부분 파일 응답인 206을 보낸 경우
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", fields.get("content-range", ""))   # content-ranged의 숫자 부분 추출
                if not match:   # 에러 처리
                    raise ValueError("잘못된 Content-Range입니다.")
                start, end, total = map(int, match.groups())  # 추출한 시작 위치, 끝 위치 전체 크기를 정수로 변환
                if start != offset or end < start or total != size or end >= total or length != end - start + 1:   # 앞서 변환한 정수들이 요청 및 오퍼와 맞는지 확인
                    raise ValueError("요청한 구간과 응답 범위가 다릅니다.")
                if offset and fields.get("etag") != etag:   # 이어 받는 응답의 etag가 이전에 저장한 etag와 같은지 확인
                    raise ValueError("이어받는 중 ETag가 변경되었습니다.")
            else:   # 그 외의 에러 처리
                raise ValueError(f"파일 요청 실패: HTTP {status}")
            if len(rest) > length:   # 응답 본문이 긴 경우 처리
                raise ValueError("응답 본문이 Content-Length를 넘었습니다.")

            # ------ <실제 본문 .part에 작성 및 진행률 갱신> ------
            with part.open("ab" if offset else "wb") as output:   # 이어 받는 위치가 있는 경우 추가 모드, 없는 경우 쓰기 모드
                state["etag"] = fields.get("etag", "")   # 이번 응답의 etag 값을 다음에 사용할 복구 정보에 저장
                save_state(meta, state)  # 임시 파일을 초기화한 뒤 새로운 etag를 기록
                remaining, data = length, rest   # 남은 본문 길이, 미리 받은 본문 변수에 저장
                while remaining:   # 이번 HTTP 응답의 본문을 모두 받을 때까지 반복
                    if self.stopped.is_set():   # 종료 신호가 설정되었는지 확인
                        raise ConnectionAbortedError("프로그램 종료")
                    data = data or conn.recv(min(CHUNK_SIZE, remaining))   # 이미 받은 data가 있으면 사용, 비어 있으면 chunk크기 만큼 수신
                    if not data:  # 연결이 끊겼을 때 처리
                        raise ConnectionError("파일 수신 중 연결이 끊겼습니다.")
                    output.write(data)   # 이번에 받은 바이트를 기록
                    offset, remaining = offset + len(data), remaining - len(data)   # 실제 받은 바이트 수만큼 저장 위치를 늘리고, 남은 본문 길이 줄이기
                    self.on_progress(file_id, f"↓ {name}", offset, size)   # 현재까지 받은 바이트 수와 전체 크기를 진행률에 전달
                    data = b""   # 사용한 chunk 비우기
            if offset != size:   # 응답을 다 받았으나 전체 파일 크기와 안 맞는 경우
                raise ConnectionError("남은 구간을 이어받습니다.")   # 남은 구간이 있으면 이어 받도록 에러 처리
        finally:
            conn.close()   # TCP 소켓 닫기

    # ------ <프로그램 재실행 시 복구 및 종료> ------
    def resume_pending(self):      # 이전 실행에서 완료 못한 다운로드를 찾아 다시 시작하는 함수
        for meta in self.download_dir.glob("*.part.json"):   # 복구 정보 파일 찾기
            try:
                state = validate_offer(json.loads(meta.read_text(encoding="utf-8")))   # 복구 정보 json으로 읽고 형식 검사
                if not isinstance(state.get("ip"), str):   # 송신자 ip가 있는지 확인
                    raise ValueError("복구할 IPv4 주소가 없습니다.")   # 송신자 ip 없으면 오류 발생하도록 한다.
                socket.inet_pton(socket.AF_INET, state["ip"])   # 송신자 주소 형식 검사
                args = (state["ip"], state["port"], state)   # 복구할 송신자 IP, HTTP 포트, 오퍼 정보를 다운로드 함수의 인자로 묶기
                threading.Thread(target=self.receive_file, args=args, daemon=True).start()   # 복구 작업을 별도 스레드에서 진행하도록 한다.
            except (OSError, ValueError, KeyError) as error:   # 에러 처리
                self.on_status(f"복구 정보 확인 필요: {meta.name} · {error}")

    def stop(self):   # 종료 신호 켜서 수신 반복 및 재접속 대기 작업을 끝내도록 한다.
        self.stopped.set()
