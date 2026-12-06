[팀 구성 및 역할]
최보광 : A 파트 - 기기 발견(mDNS) + 화면(UI)
지시현 : 파일을 보내 주는 HTTP 서버 담당. 파일 요청을 받아 전송하고, 끊기면 이어서 보내고, 여러 사람이 동시에 받을 수 있게 함
김인하 : 파일 전송 및 받기(이어받기) 구현(http_client), 프로그램 통합(main)


[파일]
config.py : 공통 설정값 (멀티캐스트 주소/포트, 알림 주기, TTL, HTTP 포트)
discovery.py : UDP 멀티캐스트(224.0.0.251:5353)로 5초마다 내 존재를 알리고 다른 기기를 찾아 목록을 관리. 15초 동안 알림이 없거나 종료 알림(TTL 0)을 받으면 목록에서 삭제

http_client.py : TCP 소켓으로 HTTP 오퍼 전송 및 파일 다운로드 수행. .part 파일과 복구 정보 저장, Range/If-Range 기반 이어받기, SHA-256 무결성 검증
http_common.py : HTTP 메시지를 받아서 읽는 공통 함수 모음 (요청 내용, 헤더, 이어받기 위치 해석)
http_server.py : 파일 요청을 받아 보내 주는 서버 (이어받기 지원, 파일이 바뀌었는지 확인, 전송 수락/거절 응답)

main.py : 기기 발견, UI, 파일 송수신 기능 등 통합. 실행 옵션 처리, TCP 요청에 따른 파일 제공·수락 처리 연결, 프로그램 시작과 종료 관리
mdns_packet.py : mDNS 패킷(헤더, PTR/SRV/TXT/A 레코드)을 struct로 바이트 단위로 직접 만들고 해석. 이름 압축 포인터 처리
ui.py : tkinter 화면 (기기 목록, 파일 보내기 버튼, 받기 수락 창, 전송 진행률). 다른 스레드의 요청은 큐에 넣고 메인 스레드에서 처리

[실행을 위한 명령어]
실행 명령 : python build.py run
이름을 지정하고 싶은 경우 --name 옵션 사용 e.g.) python build.py run --name "홍길동"
포트를 지정하고 싶은 경우 --port 옵션 사용 e.g.) python build.py run --port 8080
파일 받는 폴더의 이름을 지정하고 싶은 경우 --download-dir 옵션 사용 e.g.) python build.py run --download-dir downloads-A


[작동 원리]
같은 네트워크의 기기를 UDP(mDNS)로 찾고, 파일은 TCP 위의 HTTP로 주고받는다.
모든 피어는 디스커버리, HTTP 서버, HTTP 클라이언트, UI를 모두 가지며,
보내는 쪽과 받는 쪽은 전송할 때마다 정해진다.

1. 기기 발견 (UDP 멀티캐스트, mDNS/DNS-SD - RFC 6762, 6763)
 - 224.0.0.251:5353 그룹에 _filedrop._tcp.local 서비스를 주기적으로 알린다.
 - 다른 피어의 알림을 받아 이름, IP, HTTP 포트로 목록을 만든다.
 - TTL 동안 소식이 없으면 목록에서 지운다.

2. 전송 제안 (POST /offer)
 - 보내는 쪽이 파일을 shared/<file_id>로 복사하고 SHA-256을 계산한다.
 - 받는 쪽 서버에 POST /offer로 이름, 크기, SHA-256, file_id, 포트를 JSON으로 보낸다.
 - 받는 쪽에 수락 창이 뜨고, 수락하면 200, 거절하면 403으로 답한다.

3. 다운로드 (GET + Range - RFC 9110)
 - 받는 쪽이 보내는 쪽 서버에 GET /files/<file_id>, Range: bytes=0- 로 요청한다.
 - 서버는 206 Partial Content와 Content-Range, ETag(파일 SHA-256)를 붙여 보낸다.
 - 받는 쪽은 <file_id>.part 파일에 이어 쓰며 진행률을 표시한다.

4. 이어받기
 - 연결이 끊기면 .part 크기부터 Range: bytes=N- 와 If-Range: <ETag>로 다시 요청한다.
 - ETag가 같으면 서버는 seek(N) 후 남은 부분만 206으로 보낸다.
 - ETag가 다르면(원본이 바뀜) Range를 무시하고 전체를 200으로 보낸다.
 - 파일 밖의 범위를 요청하면 416 Range Not Satisfiable로 답한다.

5. 무결성 확인
 - 다 받으면 SHA-256을 오퍼의 값과 비교하고, 같을 때만 .part를 원래 이름으로 바꾼다.

[소켓 프로그래밍 포인트]
 - 발견은 UDP: 연결 없이 여러 기기에 한 번에 알리고, 일부 손실은 다음 알림으로 보완된다.
 - 전송은 TCP: 파일은 순서와 신뢰성이 반드시 필요하다.
 - TCP는 메시지 경계가 없으므로 헤더는 \r\n\r\n까지, 본문은 Content-Length만큼 직접 잘라 읽는다.
 - send()는 일부만 보낼 수 있어 sendall()을, 수신은 반복 recv()를 사용한다.
 - 서버는 접속마다 스레드를 하나씩 만들어 여러 요청을 동시에 처리한다.
 - http.server, requests, zeroconf 같은 라이브러리 없이 socket 모듈만 사용한다.





