[팀 구성 및 역할]
최보광 : A 파트 - 기기 발견(mDNS) + 화면(UI)
지시현 : 
김인하 : 파일 전송 및 받기(이어받기) 구현(http_client), 프로그램 통합(main)


[파일]
config.py : 공통 설정값 (멀티캐스트 주소/포트, 알림 주기, TTL, HTTP 포트)
discovery.py : UDP 멀티캐스트(224.0.0.251:5353)로 5초마다 내 존재를 알리고 다른 기기를 찾아 목록을 관리. 15초 동안 알림이 없거나 종료 알림(TTL 0)을 받으면 목록에서 삭제

http_client.py : TCP 소켓으로 HTTP 오퍼 전송 및 파일 다운로드 수행. .part 파일과 복구 정보 저장, Range/If-Range 기반 이어받기, SHA-256 무결성 검증
http_common.py : 
http_server.py : 

main.py : 기기 발견, UI, 파일 송수신 기능 등 통합. 실행 옵션 처리, TCP 요청에 따른 파일 제공·수락 처리 연결, 프로그램 시작과 종료 관리
mdns_packet.py : mDNS 패킷(헤더, PTR/SRV/TXT/A 레코드)을 struct로 바이트 단위로 직접 만들고 해석. 이름 압축 포인터 처리
ui.py : tkinter 화면 (기기 목록, 파일 보내기 버튼, 받기 수락 창, 전송 진행률). 다른 스레드의 요청은 큐에 넣고 메인 스레드에서 처리

[실행을 위한 명령어]
실행 명령 : python build.py run
이름을 지정하고 싶은 경우 --name 옵션 사용 e.g.) python build.py run --name "홍길동"
포트를 지정하고 싶은 경우 --port 옵션 사용 e.g.) python build.py run --port 8080
파일 받는 폴더의 이름을 지정하고 싶은 경우 --download-dir 옵션 사용 e.g.) python build.py run --download-dir downloads-A


[작동 원리]






