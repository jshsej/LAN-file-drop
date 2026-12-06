"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
HTTP 공통 파서
TCP로 받은 바이트 덩어리를 HTTP 메시지로 잘라내고 해석하는 함수를 모았습니다.
"""

def recv_headers(conn): # 헤더 끝까지 받아서 헤더 글자, 남은 바이트를 돌려줍니다.
    data = b"" # 데이터를 받을 빈 공간을 만듭니다.
    while b"\r\n\r\n" not in data: # 헤더 끝이 나올 때 까지 반복합니다.
        chunk = conn.recv(4096) # 소켓에서 최대 4096 바이트를 받습니다.
        if not chunk: # 0바이트면 상대가 연결을 끊은 것으로 None을 반환합니다.
            return None, b""
        data += chunk # 받은 데이터를 이어서 합칩니다.
        if len(data) > 64 * 1024: # 헤더가 64KB를 넘도록 끝이 안나오면 에러를 냅니다.
            raise ValueError("header too large")

    head, rest = data.split(b"\r\n\r\n", 1) # 헤더 끝이 처음 나오면 앞은 헤더, 뒤는 rest로 나눕니다.
    return head.decode("iso-8859-1"), rest # 헤더는 글자로 바꾸고, rest는 바이트로 다시 보냅니다.

def parse_request(head): # 헤더 글자를 받아 어떤 요청인지 정리합니다.
    lines = head.split("\r\n") # 헤더를 줄단위로 자릅니다.

    method, path, version = lines[0].split(" ", 2) # 첫 줄을 공백을 기준으로 나눕니다.

    headers = {} 
    for line in lines[1:]: # 첫 줄을 제외하고 나머지 줄에서
        if ":" in line: # 줄에 ":" 표시가 있을 때
            name, value = line.split(":", 1) # ":"를 기준으로 이름과 값으로 나눕니다.
            headers[name.strip().lower()] = value.strip() # 앞뒤 공백을 지우고 소문자로 바꿉니다.
            # http 헤더는 대소문자를 구분하지 않아 다른 코드에서 소문자로 찾을 수 있습니다.

    return method, path, version, headers

def parse_range(range_value, size): # 파일의 바이트 시작과 끝을 계산하는 함수입니다.
    if not range_value or not range_value.startswith("bytes="): # Range 헤더가 없거나 "bytes="로 시작하지 않으면
        return None # 전체를 보냅니다.

    spec = range_value[len("bytes="):].strip() # 앞의 "bytes="를 떼어내고 숫자 부분만 남겨 공백을 제거합니다.

    if "," in spec: # ,로 하는 여러 구간 요청이 오면 
        return None # 전체를 보냅니다.

    start_str, dash, end_str = spec.partition("-") # -를 기준으로 앞, - , 뒤 3조각으로 나눕니다.
    if dash == "": # "-"가 아예 없으면 형식 오류이므로 
        return None # 전체를 보냅니다.

    try:
        if start_str == "": # start_str 부분이 비었다면
            length = int(end_str) # end_str을 숫자로 바꿔 length에 저장합니다.
            if length <= 0: # length가 0바이트 이하면
                return "invalid" # invalid를 반환합니다.
            start = max(size - length, 0) # 시작을 전체 사이즈에서 length를 뺀 만큼 넣습니다. 음수면 0
            end = size - 1 # 끝을 전체 size에서 1을 뺀 값을 넣습니다.
        else:
            start = int(start_str) # start_str을 숫자로 바꿔 start에 저장합니다.
            if end_str: # 끝 부분이 있다면
                end = int(end_str) # 숫자로 바꿔 end에 넣습니다.
            else: # 끝 부분이 없다면
                end = size - 1 # 전체 사이즈에서 1을 뺸 값을 넣습니다.
 
    except ValueError: # 숫자가 아닌 글자가 들어오면
        return None # 전체를 보냅니다.

    if start >= size or start > end: # 파일 밖이거나 시작이 끝보다 뒤면 
        return "invalid" # invalid를 반환합니다.

    end = min(end, size - 1) # 끝이 파일보다 길면 파일 끝으로 줄입니다.
    return start, end # 최종 구간을 반환합니다.

def recv_body(conn, rest, length): # 본문을 length 바이트만큼 받습니다.
    # (recv_headers가 돌려준 값)
    body = rest # rest는 헤더를 읽을 때 같이 딸려온 본문 앞부분입니다.
    while len(body) < length: # length만큼 받지 못했으면 계속 반복합니다.
        chunk = conn.recv(min(64 * 1024, length - len(body))) # 남은 양 만큼 받습니다.
        if not chunk: # 본문을 다 받기 전에 끊기면 에러를 발생시킵니다.
            raise ConnectionError("body incomplete")
        body += chunk # 받은 조각들을 이어서 합칩니다.
    return body[:length] # 넘친 부분은 잘라 length만큼 반환합니다.

    