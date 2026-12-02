# LAN File Drop - 컴퓨터네트워크 HW2 (소켓 프로그래밍 팀 프로젝트)
# 팀: 최보광(A), 지시현(B), 김인하(C)
# 빌드 스크립트 담당: 지시현 (B)
#
# Python 프로젝트라 따로 컴파일할 필요는 없다. `make`는 문법 검사(바이트코드 컴파일)만 한다.
#
#   make              문법 검사 (= make build)
#   make run          기본 설정으로 실행 (이름 = 컴퓨터 이름, 포트 8080)
#   make run NAME=내PC PORT=8081
#   make peer-a       같은 PC 테스트용 피어 A (포트 8080, downloads-A)
#   make peer-b       같은 PC 테스트용 피어 B (포트 8081, downloads-B)
#   make server       B의 HTTP 서버만 단독 실행 (curl 테스트용)
#   make test         단위 테스트 실행
#   make clean        __pycache__ 삭제

# macOS/Linux는 python3, Windows는 python. (Windows의 python3는 스토어 바로가기라 실행이 안 될 수 있어 직접 확인한다)
# 다른 인터프리터를 쓰려면: make run PYTHON=py
ifndef PYTHON
ifeq ($(OS),Windows_NT)
PYTHON := python
else
PYTHON := $(shell python3 -c "import sys" >/dev/null 2>&1 && echo python3 || echo python)
endif
endif

NAME ?=
PORT ?= 8080
IP   ?=

RUN_ARGS := --port $(PORT)
ifneq ($(strip $(NAME)),)
RUN_ARGS += --name "$(NAME)"
endif
ifneq ($(strip $(IP)),)
RUN_ARGS += --ip $(IP)
endif

.PHONY: all build run peer-a peer-b server test clean

all: build

build:
	$(PYTHON) -m compileall -q .

run: build
	$(PYTHON) main.py $(RUN_ARGS)

peer-a: build
	$(PYTHON) main.py --name "peer-A" --port 8080 --download-dir downloads-A

peer-b: build
	$(PYTHON) main.py --name "peer-B" --port 8081 --download-dir downloads-B

server: build
	$(PYTHON) http_server.py

test:
	$(PYTHON) -m unittest discover -s tests -v

# 받은 파일(downloads/)과 공유 복사본(shared/)은 이어받기에 필요할 수 있어서 지우지 않는다.
# rm 대신 Python으로 지워서 Windows/macOS/Linux 모두 동작하게 한다.
clean:
	$(PYTHON) -c "import shutil, pathlib; [shutil.rmtree(p, ignore_errors=True) for p in pathlib.Path('.').rglob('__pycache__')]"
