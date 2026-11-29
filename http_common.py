"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 공통 파서
- TCP로 받은 바이트에서 HTTP 메시지를 잘라내고 해석한다.
"""

def recv_headers(conn):
    """헤더 끝(빈 줄)까지 받아서 (헤더 글자, 남은 바이트)를 돌려준다."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:                  # 0바이트 = 상대가 연결을 끊음
            return None, b""
        data += chunk
        if len(data) > 64 * 1024:      # 헤더가 64KB를 넘으면 비정상 요청
            raise ValueError("header too large")

    head, rest = data.split(b"\r\n\r\n", 1)
    return head.decode("iso-8859-1"), rest

def parse_request(head):
    """헤더 글자 → (메서드, 경로, 버전, 헤더 dict)"""
    lines = head.split("\r\n")

    method, path, version = lines[0].split(" ", 2)

    headers = {}
    for line in lines[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()

    return method, path, version, headers

def parse_range(range_value, size):
    """
    Range 헤더를 해석해서 보낼 구간을 정한다. (RFC 9110)
      - (start, end) : 이 구간을 206으로 보내기 (end 포함)
      - None         : Range가 없거나 형식이 이상함 → 전체를 200으로 보내기
      - "invalid"    : 범위가 파일 밖 → 416 보내기
    """
    # Range 헤더가 없거나 "bytes="로 시작하지 않으면 무시
    if not range_value or not range_value.startswith("bytes="):
        return None

    spec = range_value[len("bytes="):].strip()   # "bytes=10-" → "10-"

    if "," in spec:          # "0-4,10-14"처럼 여러 구간 요청은 지원하지 않음 → 전체 보내기
        return None

    start_str, dash, end_str = spec.partition("-")   # "10-" → "10", "-", ""
    if dash == "":           # "-"가 아예 없으면 형식 오류 → 무시
        return None

    try:
        if start_str == "":
            # "bytes=-5" : 마지막 5바이트
            length = int(end_str)
            if length <= 0:
                return "invalid"
            start = max(size - length, 0)
            end = size - 1
        else:
            # "bytes=10-4" 또는 "bytes=10-" (끝이 없으면 파일 끝까지)
            start = int(start_str)
            end = int(end_str) if end_str else size - 1
    except ValueError:       # 숫자가 아닌 글자가 들어옴 → 무시
        return None

    if start >= size or start > end:   # 파일 밖이거나 시작이 끝보다 뒤
        return "invalid"

    end = min(end, size - 1)           # 끝이 파일보다 길면 파일 끝으로 줄이기
    return start, end

def recv_body(conn, rest, length):
    """
    본문을 정확히 length 바이트만큼 읽는다.
    rest = 헤더를 읽을 때 같이 딸려온 본문 앞부분 (recv_headers가 돌려준 값)
    """
    body = rest
    while len(body) < length:
        chunk = conn.recv(min(64 * 1024, length - len(body)))
        if not chunk:                     # 본문을 다 받기 전에 끊김
            raise ConnectionError("body incomplete")
        body += chunk
    return body[:length]

    