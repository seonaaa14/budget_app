"""사용자에게 '원인 + 힌트'로 보여줄 수 있는 예외."""


class AppError(Exception):
    """프로그램이 예상한 모든 오류의 부모 클래스."""

    exit_code: int = 1

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(AppError):
    """입력값이 규칙에 맞지 않음."""


class NotFoundError(AppError):
    """요청한 데이터가 없음."""


class DataFileError(AppError):
    """저장 파일이 손상되었거나 읽을 수 없음."""
