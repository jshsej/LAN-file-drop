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