"""공통 관심사(예외 처리, 실행 로그, 시간 측정)를 분리한 데코레이터."""
import errno
import functools
import logging
import sys
import time
from collections.abc import Callable
from typing import ParamSpec

from .errors import AppError

P = ParamSpec("P")
logger = logging.getLogger("budget_app")


def print_error(message: str, hint: str = "") -> None:
    print(f"[오류] {message}", file=sys.stderr)
    if hint:
        print(f"[힌트] {hint}", file=sys.stderr)


OS_REASONS: dict[int, str] = {
    errno.EACCES: "권한이 없습니다",
    errno.EPERM: "권한이 없습니다",
    errno.ENOENT: "파일이나 폴더가 없습니다",
    errno.ENOSPC: "디스크 공간이 부족합니다",
    errno.EISDIR: "폴더는 파일로 쓸 수 없습니다",
    errno.ENOTDIR: "경로에 폴더가 아닌 것이 있습니다",
    errno.EEXIST: "같은 이름의 파일이 이미 있습니다",
}


def handle_errors(func: Callable[P, int]) -> Callable[P, int]:
    """예외를 스택트레이스 대신 '원인 + 힌트'와 종료 코드로 바꾼다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except AppError as error:
            print_error(error.message, error.hint)
            return error.exit_code
        except (KeyboardInterrupt, EOFError):
            print()
            print_error("입력이 중단되어 저장하지 않았습니다.", "다시 실행해 주세요.")
            return 130
        except UnicodeError:
            print_error("글자 인코딩 문제로 처리하지 못했습니다.", "UTF-8 터미널/파일을 사용하세요.")
            return 1
        except OSError as error:
            print_error(
                f"파일 처리에 실패했습니다: {OS_REASONS.get(error.errno or 0, '알 수 없는 원인')} ({error.filename or ''})",
                "경로, 권한, 디스크 공간을 확인하세요.",
            )
            return 1
        except Exception as error:  # 마지막 안전망
            logger.exception("예상하지 못한 오류")
            print_error(
                "예상하지 못한 오류가 발생했습니다.",
                "데이터 폴더의 app.log 를 확인하세요.",
            )
            return 1

    return wrapper


def log_execution(func: Callable[P, int]) -> Callable[P, int]:
    """명령 실행의 시작과 종료를 app.log 에 남긴다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        logger.info("start %s", func.__name__)
        try:
            code = func(*args, **kwargs)
        except BaseException as error:
            logger.info("fail %s: %s", func.__name__, type(error).__name__)
            raise
        logger.info("end %s code=%s", func.__name__, code)
        return code

    return wrapper


def measure_time(func: Callable[P, int]) -> Callable[P, int]:
    """실행 시간을 app.log 에 남긴다 (대화형 명령은 입력 대기 시간 포함)."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        started = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            logger.info("time %s %.1fms", func.__name__, elapsed)

    return wrapper
