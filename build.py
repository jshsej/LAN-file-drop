# Windows와 macOS에서 함께 사용하는 간단한 빌드 스크립트
# Windows는 python build.py, macOS는 python3 build.py로 사용

import argparse
import py_compile
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent  # 실행한 위치와 관계없이 프로젝트 폴더를 사용


def main():
    # ------ <명령 선택> ------
    parser = argparse.ArgumentParser(description="LAN File Drop 문법 검사와 실행")
    parser.add_argument("command", nargs="?", default="build", choices=("build", "run", "test"))
    parser.add_argument("args", nargs=argparse.REMAINDER, help="run 뒤에 main.py 실행 옵션을 넣는다.")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        parser.error("Python 3.10 이상이 필요합니다.")
    if args.command != "run" and args.args:
        parser.error("추가 옵션은 run 명령에서만 사용할 수 있습니다.")

    # ------ <문법 검사> ------
    if args.command in ("build", "run"):
        try:
            for source in sorted(ROOT.glob("*.py")):
                py_compile.compile(str(source), doraise=True)
        except (py_compile.PyCompileError, OSError) as error:
            print(error, file=sys.stderr)
            return 1  # 문법 오류가 있으면 프로그램을 실행하지 않는다.
        print("문법 검사 완료", flush=True)
    if args.command == "build":
        return 0

    # ------ 프로그램 실행 또는 테스트 ------
    if args.command == "run":
        command = [sys.executable, "main.py", *args.args]
    else:
        command = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    return subprocess.run(command, cwd=ROOT).returncode  # 같은 Python을 사용하고 오류 코드도 전달한다.


if __name__ == "__main__":
    raise SystemExit(main())
