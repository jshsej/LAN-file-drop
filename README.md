# LAN File Drop

컴퓨터 네트워크 HW2의 소켓 프로그래밍 팀 프로젝트 (file-drop)
같은 LAN의 기기를 UDP mDNS/DNS-SD로 찾고, TCP 위의 HTTP로 파일을 주고받는다.
받는 사람이 수락한 뒤 다운로드하며, 연결이 끊기면 `.part` 파일부터 이어받는다.

## 실행

Python 3.10 이상과 Tkinter를 사용

프로젝트 폴더에서 다음 명령을 실행한다.

**전체 프로그램의 시작 파일은 `main.py`이다.**
`main.py`는 HTTP 서버를 먼저 준비하고 기기 발견과 UI를 연결한다.
`.py`가 Python에 연결된 Windows 환경에서는 `main.py` 더블클릭으로도 기본 설정 실행이 가능하다.
VS Code에서 파일을 한 번 클릭하는 동작은 코드를 여는 동작이다.

두 기기를 같은 네트워크에 연결하고 서로 다른 이름으로 실행한다.
목록에서 상대 기기를 선택하고 **파일 보내기**를 누른다.
받는 기기의 수락 창에서 **예(Yes)**를 누르면 다운로드를 시작한다.

### 같은 PC에서 두 피어 실행

터미널을 두 개 열고 서로 다른 HTTP 포트와 이름을 사용한다.

```powershell
python main.py --name "피어-A" --port 8080 --download-dir downloads-A
python main.py --name "피어-B" --port 8081 --download-dir downloads-B
```

인터페이스 자동 선택이 틀리면 `--ip`에 자신의 LAN IPv4 주소를 지정한다.


학교 Wi-Fi가 기기 간 통신이나 멀티캐스트를 막으면 개인 공유기 또는 핫스팟에서 시연한다.
방화벽에서 사용하는 HTTP 포트와 UDP 5353 통신이 가능한지도 확인한다.

## 전송 과정

1. A의 `Discovery`가 `_filedrop._tcp.local` 서비스를 알리고 상대 IP와 HTTP 포트를 찾는다.
2. C의 `send_file(peer, path)`가 선택한 파일을 `shared/<file_id>`로 복사하고 SHA-256을 계산한다.
3. 송신자가 수신자에게 `POST /offer`로 파일 정보를 보낸다.
4. 수신자는 A의 수락 창으로 응답한다. 수락은 `200`, 거절은 `403`이다.
5. 수신자의 C 클라이언트가 송신자에게 `GET /files/<file_id>`를 요청한다.
6. B의 서버가 파일을 보내고, 수신자는 `downloads/<file_id>.part`에 저장한다.
7. 수신 크기와 SHA-256이 오퍼와 일치하면 임시 파일을 원래 이름으로 바꾼다.

오퍼의 예시는 다음과 같다. `port`는 **송신자**의 HTTP 포트이다.
다운로드 IP는 JSON의 임의 주소가 아니라 POST 연결의 실제 송신자 주소를 사용한다.

```json
{
  "from": "홍길동-PC",
  "name": "report.pdf",
  "size": 1048576,
  "sha256": "64자리 SHA-256 값",
  "file_id": "32자리 파일 ID",
  "port": 8080
}
```

### 이어받기와 If-Range

처음에는 `Range: bytes=0-`를 요청한다. 빈 파일은 Range 없이 받는다.
연결이 끊기면 실제 `.part` 크기와 이전 응답의 강한 ETag를 사용한다.

```http
GET /files/<file_id> HTTP/1.1
Host: 192.168.0.12:8080
Range: bytes=65536-
If-Range: "이전 응답의 ETag"
Connection: close
```

- ETag가 같으면 서버가 `206 Partial Content`로 남은 구간을 보낸다.
- ETag가 다르면 서버가 `200 OK`로 전체 파일을 보내며, 클라이언트는 `.part`를 비우고 다시 쓴다.
- 잘못된 범위는 `416 Range Not Satisfiable`이다.
- `206`에서는 `Content-Range`와 실제 쓰기 위치도 검사한다.
- 마지막 SHA-256이 오퍼와 다르면 완성 파일로 바꾸지 않는다. 송신자에게 새 전송을 요청한다.

이 프로그램의 ETag는 파일 내용의 SHA-256을 큰따옴표로 감싼 값이다.
If-Range 동작은 [RFC 9110 §13.1.5](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5)를 따른다.
전송 중 원본 편집의 영향을 줄이기 위해 송신자는 선택한 원본 대신 공유 폴더의 복사본을 제공한다.

### 재접속과 프로그램 재시작

연결 종료와 시간 초과는 최대 5회까지 시도하며, 시도 사이에는 1초를 기다린다.
진행 중인 파일의 정보는 `<file_id>.part.json`에 저장한다.
여기에는 수락한 오퍼, 송신자 IP와 포트, 마지막 ETag가 들어 있다.

수신 프로그램을 다시 실행하면 이 정보를 읽어 수락했던 다운로드를 자동 복구한다.
송신자도 실행 중이어야 하며, 송신자의 `shared/<file_id>`가 남아 있어야 한다.
재시도 횟수를 넘겨도 `.part`와 JSON을 지우지 않으므로 다음 실행에서 다시 시도할 수 있다.

기본 저장 위치는 프로젝트 폴더 안의 `downloads/`이다.
동일한 이름의 완성 파일이 있으면 `파일 (1).확장자`처럼 저장하여 기존 파일을 보존한다.
송신 복사본은 재접속을 위해 `shared/`에 유지한다. 전송을 모두 마친 뒤 정리할 수 있다.

## 파일과 역할 분담

| 담당 | 이름 | 주요 파일 | 구현 내용 |
| --- | --- | --- | --- |
| A | 최보광 | `mdns_packet.py`, `discovery.py`, `ui.py` | 기기 발견(mDNS)과 화면(UI): UDP 멀티캐스트, mDNS 패킷 직접 생성·파싱, TTL 기반 기기 목록, Tkinter 기기 목록·수락 창·진행률 |

### A 파트 파일 (최보광)

- `mdns_packet.py`: mDNS 패킷(헤더, PTR/SRV/TXT/A 레코드)을 `struct`로 바이트 단위로 직접 만들고 해석한다. 다른 기기가 보낸 패킷의 이름 압축 포인터도 처리한다.
- `discovery.py`: UDP 멀티캐스트(`224.0.0.251:5353`)로 5초마다 내 이름·IP·HTTP 포트를 알리고, 다른 기기의 알림을 받아 목록을 만든다. 15초 동안 알림이 없거나 종료 알림(TTL 0)을 받으면 목록에서 지운다.
- `ui.py`: Tkinter 화면(기기 목록, 파일 보내기, 받기 수락 창, 진행률). 서버·다운로드 스레드의 요청은 큐에 넣고 메인 스레드가 100ms마다 꺼내 처리한다.
| B | 지시현 | `http_common.py`, `http_server.py` | HTTP 메시지 경계와 요청 파싱, Range와 200·206·416, TCP 연결별 스레드 |
| C | 김인하 | `http_client.py`, `main.py`, `README.md` | TCP 오퍼 전송, `.part`와 If-Range, SHA-256, 재접속·재시작 복구, A/B 통합과 실행 문서 |

C 통합 시 B의 `handle_get_file()`에는 ETag·If-Range 처리와 선택적인 공유 폴더·진행률 인자를 추가했다.
B의 기존 Range 계산, 파일 전송 반복문, 독립 실행 방법은 재사용한다.
A의 수락 창은 `messagebox.askyesno()`를 사용하며, 사용자가 답할 때까지 서버 스레드가 기다린다.

### 코드 읽는 순서

1. `http_client.py`의 `request()`: TCP 연결 → HTTP 요청 송신 → 응답 헤더 수신
2. `send_file()`: 공유 복사본 준비 → SHA-256 → POST 오퍼
3. `receive_file()`과 `_download()`: 복구 정보 → Range 수신 → 해시 확인 → 이름 변경
4. `main.py`의 `FileServer`: POST는 수락 창으로, GET은 B의 파일 처리로 연결
5. `main()`: 서버 시작 → Discovery 시작 → 미완료 전송 복구 → UI 실행

네트워크에 `requests`, `http.server`, `zeroconf`는 사용하지 않는다.
TCP는 메시지 경계가 없으므로 헤더는 `\r\n\r\n`, 본문은 `Content-Length`로 구분한다.
`sendall()`로 부분 송신을 처리하고, 수신은 반복 `recv()`로 처리한다.

## 테스트

```powershell
python -m unittest discover -s tests -v
```

DNS 패킷 테스트와 실제 로컬 TCP 연결을 사용하는 전송 테스트를 실행한다.
오퍼 수락·거절, 한글 이름, 자동 재접속, 프로세스 재시작 복구, If-Range,
빈 파일, SHA-256 불일치, 기존 파일 보존, 잘못된 범위와 오퍼를 확인한다.
서로 다른 PC와 학교 네트워크에서의 시연은 별도로 확인한다.

## 데모 순서

1. 서로 다른 이름으로 실행하고 피어 목록을 보여 준다.
2. 큰 파일을 제안하고 수신자 화면에서 수락한다.
3. 전송 중 연결을 잠시 끊거나 수신 프로그램을 종료한다.
4. 재접속 또는 재실행 후 `.part`부터 이어받는 상태를 보여 준다.
5. 수신 완료 메시지의 SHA-256 일치와 저장 파일을 확인한다.
6. Wireshark에서 mDNS와 HTTP의 `Range`, `If-Range`, `206` 응답을 확인한다.
