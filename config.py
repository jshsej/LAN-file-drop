"""
LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
공통 설정값. 각 담당자는 자기 섹션의 값만 추가/수정한다.
"""

# ---------------- 디스커버리 (A: 최보광) ----------------
MDNS_GROUP = "224.0.0.251"      # RFC 6762 mDNS IPv4 멀티캐스트 주소 (링크 로컬, 라우터가 전달하지 않음)
MDNS_PORT = 5353                # RFC 6762 mDNS 포트
SERVICE_TYPE = "_filedrop._tcp.local"   # RFC 6763 DNS-SD 서비스 타입
ANNOUNCE_INTERVAL = 5.0         # 몇 초마다 내 존재를 다시 알릴지
RECORD_TTL = 15                 # 레코드 TTL(초). 이 시간 동안 소식이 없으면 피어 목록에서 제거

# ---------------- HTTP 서버 (B) ----------------
HTTP_PORT = 8080
SHARE_DIR = "shared"            # 보낼 파일 넣어두는 폴더

# ---------------- HTTP 클라이언트 (C) ----------------
CHUNK_SIZE = 64 * 1024
