# C : TCP 오퍼 전송, 파일 이어받기, SHA-256 검사를 담당한다.

# ------ 모듈과 공통 설정 ------
import hashlib
import json
import re
import shutil
import socket
import threading
import uuid
from pathlib import Path

from config import CHUNK_SIZE, HTTP_PORT, SHARE_DIR
from http_common import recv_headers, parse_request as parse_headers

TIMEOUT = 10
OFFER_TIMEOUT = 40  # 수락 창이 응답할 시간을 확보한다.
MAX_RETRIES = 5
RETRY_DELAY = 1

# ------ 파일 검사와 복구 정보 저장 ------
def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while True:
            chunk = file.read(CHUNK_SIZE)  # 큰 파일도 나누어 읽는다.
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def validate_offer(offer):
    if not isinstance(offer, dict):
        raise ValueError("오퍼는 JSON 객체여야 합니다.")
    file_id, name = offer.get("file_id"), offer.get("name")
    size, digest, port = offer.get("size"), offer.get("sha256"), offer.get("port")
    if not isinstance(file_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", file_id):
        raise ValueError("잘못된 파일 ID입니다.")
    if not isinstance(name, str) or name in (".", "..") or not re.fullmatch(r'[^/\\\x00-\x1f<>:"|?*]+', name):
        raise ValueError("잘못된 파일 이름입니다.")
    reserved = re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".")[0], re.I)
    if name.rstrip(" .") != name or reserved:  # Windows 장치 이름과 잘못된 경로를 거절한다.
        raise ValueError("사용할 수 없는 파일 이름입니다.")
    if type(size) is not int or size < 0 or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("잘못된 파일 크기 또는 HTTP 포트입니다.")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise ValueError("잘못된 SHA-256 값입니다.")
    return dict(offer, sha256=digest.lower())


def save_state(path, state):
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)  # 저장 도중 종료되어도 이전 JSON을 보존한다.


# ------ TCP 연결과 HTTP 요청 ------
def request(ip, port, method, path, body=b"", headers=None, timeout=TIMEOUT):
    conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        conn.settimeout(timeout)
        conn.connect((ip, port))
        fields = {"Host": f"{ip}:{port}", "Content-Length": str(len(body)), "Connection": "close"}
        fields.update(headers or {})
        head = f"{method} {path} HTTP/1.1\r\n"
        head += "".join(f"{key}: {value}\r\n" for key, value in fields.items())
        conn.sendall((head + "\r\n").encode("ascii") + body)
        head, rest = recv_headers(conn)  # 헤더와 함께 받은 본문도 유지한다.
        if head is None:
            raise ConnectionError("HTTP 응답 전에 연결이 끊겼습니다.")
        version, status, _, fields = parse_headers(head)  # 공통 파서로 상태 줄과 헤더를 읽는다.
        if version not in ("HTTP/1.0", "HTTP/1.1") or any(":" not in line for line in head.split("\r\n")[1:]):
            raise ValueError("잘못된 HTTP 응답입니다.")
        return conn, int(status), fields, rest
    except Exception:
        conn.close()
        raise


# ------ 클라이언트 상태와 UI 연결 ------
class FileClient:
    def __init__(self, name, port=HTTP_PORT, share_dir=SHARE_DIR, download_dir="downloads",
                 on_progress=None, on_status=None):
        self.name, self.port = name, port
        self.share_dir, self.download_dir = Path(share_dir), Path(download_dir)
        for folder in (self.share_dir, self.download_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.on_progress = on_progress or (lambda *args: None)
        self.on_status = on_status or print
        self.files = {}  # 송신 파일 ID와 원래 이름을 연결한다.
        self.stopped = threading.Event()
        self._lock, self._active = threading.Lock(), set()

    # ------ 파일 준비와 오퍼 전송 ------
    def send_file(self, peer, path):
        path, file_id = Path(path), uuid.uuid4().hex
        shared = self.share_dir / file_id
        self.on_status(f"{path.name} 전송 준비 중...")
        shutil.copyfile(path, shared)  # 원본 편집이 전송 중인 복사본에 영향을 주지 않게 한다.
        offer = validate_offer({"from": self.name, "name": path.name, "size": shared.stat().st_size,
                                "sha256": file_sha256(shared), "file_id": file_id, "port": self.port})
        with self._lock:
            self.files[file_id] = offer
        body = json.dumps(offer, ensure_ascii=False).encode("utf-8")
        conn, status, _, _ = request(peer["ip"], peer["port"], "POST", "/offer", body,
                                    {"Content-Type": "application/json"}, OFFER_TIMEOUT)
        conn.close()
        if status == 403:
            self.on_status(f"{peer['name']}님이 {path.name} 받기를 거절했습니다.")
            return False
        if status != 200:
            raise ValueError(f"오퍼 요청 실패: HTTP {status}")
        self.on_status(f"{peer['name']}님이 수락했습니다. 상대가 파일을 내려받습니다.")
        return True

    # ------ 이어받기 준비와 재접속 ------
    def receive_file(self, ip, port, offer):
        offer = validate_offer(offer)
        file_id, name, size = offer["file_id"], offer["name"], offer["size"]
        with self._lock:
            if file_id in self._active:  # 같은 .part에 두 스레드가 쓰지 않게 한다.
                return None
            self._active.add(file_id)
        part = self.download_dir / f"{file_id}.part"
        meta = part.with_suffix(".part.json")
        try:
            state = dict(offer, ip=ip, port=port, etag="")
            if meta.exists():
                saved = json.loads(meta.read_text(encoding="utf-8"))
                same_file = isinstance(saved, dict) and all(saved.get(k) == offer[k] for k in ("file_id", "sha256", "size"))
                if same_file:
                    state["etag"] = saved.get("etag", "")
            save_state(meta, state)
            for attempt in range(MAX_RETRIES):
                if self.stopped.is_set():
                    return None
                try:
                    self._download(ip, port, offer, part, meta, state)
                    break
                except OSError as error:
                    if attempt == MAX_RETRIES - 1:
                        raise
                    self.on_status(f"연결 중단: {error} · {RETRY_DELAY}초 후 이어받기")
                    if self.stopped.wait(RETRY_DELAY):
                        return None

            # ------ SHA-256 검사와 완성 파일 저장 ------
            self.on_status(f"{name} SHA-256 검사 중...")
            if part.stat().st_size != size or file_sha256(part) != offer["sha256"]:
                raise ValueError("SHA-256 불일치: 원본 변경 또는 손상입니다. 다시 전송을 요청하세요.")
            with self._lock:
                target, count = self.download_dir / name, 1
                original = target
                while target.exists():  # 기존 파일을 덮어쓰지 않는다.
                    target = original.with_stem(f"{original.stem} ({count})")
                    count += 1
                part.rename(target)
            meta.unlink(missing_ok=True)
            self.on_progress(file_id, f"↓ {name}", size, size)
            self.on_status(f"수신 완료 · SHA-256 일치: {target}")
            return target
        except (OSError, ValueError) as error:
            self.on_status(f"수신 실패: {error} (.part와 복구 정보는 보존함)")
            return None
        finally:
            with self._lock:
                self._active.discard(file_id)

    # ------ Range 요청과 본문 수신 ------
    def _download(self, ip, port, offer, part, meta, state):
        file_id, name, size = offer["file_id"], offer["name"], offer["size"]
        offset = part.stat().st_size if part.exists() else 0
        if part.exists() and offset == size and file_sha256(part) == offer["sha256"]:
            return  # 수신 후 이름을 바꾸기 전에 종료된 경우를 복구한다.
        etag = state.get("etag", "")
        strong_etag = isinstance(etag, str) and re.fullmatch(r'"[\x21\x23-\x7e]*"', etag)
        if offset >= size or not strong_etag:
            offset = 0  # 검증할 수 없는 임시 내용은 이어붙이지 않는다.
        headers = {"Range": f"bytes={offset}-"} if size else {}
        if offset:
            headers["If-Range"] = etag
        conn, status, fields, rest = request(ip, port, "GET", f"/files/{file_id}", headers=headers)
        try:
            # ------ 200·206 응답과 범위 검증 ------
            length = int(fields.get("content-length", "-1"))
            if "transfer-encoding" in fields or length < 0:
                raise ValueError("Content-Length가 있는 응답이 필요합니다.")
            if status == 200:
                offset = 0  # 원본이 바뀌면 이전 .part를 비우고 다시 쓴다.
                if length != size:
                    raise ValueError("원본 크기가 변경되었습니다. 다시 전송을 요청하세요.")
            elif status == 206:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", fields.get("content-range", ""))
                if not match:
                    raise ValueError("잘못된 Content-Range입니다.")
                start, end, total = map(int, match.groups())
                if start != offset or end < start or total != size or end >= total or length != end - start + 1:
                    raise ValueError("요청한 구간과 응답 범위가 다릅니다.")
                if offset and fields.get("etag") != etag:
                    raise ValueError("이어받는 중 ETag가 변경되었습니다.")
            else:
                raise ValueError(f"파일 요청 실패: HTTP {status}")
            if len(rest) > length:
                raise ValueError("응답 본문이 Content-Length를 넘었습니다.")

            # ------ .part 쓰기와 진행률 갱신 ------
            with part.open("ab" if offset else "wb") as output:
                state["etag"] = fields.get("etag", "")
                save_state(meta, state)  # 임시 파일을 초기화한 뒤 새 ETag를 저장한다.
                remaining, data = length, rest
                while remaining:
                    if self.stopped.is_set():
                        raise ConnectionAbortedError("프로그램 종료")
                    data = data or conn.recv(min(CHUNK_SIZE, remaining))
                    if not data:
                        raise ConnectionError("파일 수신 중 연결이 끊겼습니다.")
                    output.write(data)
                    offset, remaining = offset + len(data), remaining - len(data)
                    self.on_progress(file_id, f"↓ {name}", offset, size)
                    data = b""
            if offset != size:
                raise ConnectionError("남은 구간을 이어받습니다.")
        finally:
            conn.close()

    # ------ 재실행 복구와 종료 ------
    def resume_pending(self):
        for meta in self.download_dir.glob("*.part.json"):
            try:
                state = validate_offer(json.loads(meta.read_text(encoding="utf-8")))
                if not isinstance(state.get("ip"), str):
                    raise ValueError("복구할 IPv4 주소가 없습니다.")
                socket.inet_pton(socket.AF_INET, state["ip"])
                args = (state["ip"], state["port"], state)
                threading.Thread(target=self.receive_file, args=args, daemon=True).start()
            except (OSError, ValueError, KeyError) as error:
                self.on_status(f"복구 정보 확인 필요: {meta.name} · {error}")

    def stop(self):
        self.stopped.set()
