"""입력 문자열을 검사하고 알맞은 타입으로 바꾸는 순수 함수들."""
import re
from datetime import date

from .errors import ValidationError

TYPES: tuple[str, ...] = ("income", "expense")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MONTH_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
_AMOUNT_RE = re.compile(r"[0-9]{1,3}(,[0-9]{3})+|[0-9]+")


def parse_date(text: str) -> str:
    text = text.strip()
    error = ValidationError("날짜 형식이 올바르지 않습니다 (연-월-일).", "예: 2024-01-15")
    if not _DATE_RE.fullmatch(text):
        raise error
    try:
        date.fromisoformat(text)  # 2024-02-30 같은 없는 날짜를 걸러낸다
    except ValueError:
        raise error from None
    return text


def parse_month(text: str) -> str:
    text = text.strip()
    if not _MONTH_RE.fullmatch(text) or text.startswith("0000"):
        raise ValidationError("월 형식이 올바르지 않습니다 (연-월).", "예: 2024-01")
    return text


def parse_type(text: str) -> str:
    text = text.strip().lower()
    text = {"수입": "income", "지출": "expense"}.get(text, text)
    if text not in TYPES:
        raise ValidationError(f"허용되지 않은 구분입니다: '{text}'", "1(수입) 또는 2(지출)를 입력하세요.")
    return text


def parse_amount(text: str) -> int:
    text = text.strip()
    error = ValidationError("금액은 양수 정수여야 합니다.", "예: 15000 또는 15,000")
    if len(text) > 20 or not _AMOUNT_RE.fullmatch(text):
        raise error
    value = int(text.replace(",", ""))
    if value <= 0:
        raise error
    return value


def parse_category_name(text: str) -> str:
    name = text.strip()
    if not name or len(name) > 30 or "," in name or not name.isprintable() or name.isdecimal() \
            or name.lower() in ("취소", "q"):
        raise ValidationError(
            "카테고리명이 올바르지 않습니다.", "쉼표 없는 1~30자 이름을 입력하세요 (숫자만은 안 됩니다). 예: 간식"
        )
    return name


def parse_tags(text: str) -> list[str]:
    """'a, b,a' -> ['a', 'b'] (공백 제거, 중복 제거, 순서 유지)."""
    return list(dict.fromkeys(t.strip() for t in text.split(",") if t.strip()))


def parse_day(text: str) -> int:
    text = text.strip()
    if not re.fullmatch(r"[0-9]{1,2}", text) or not 1 <= int(text) <= 31:
        raise ValidationError("반복 날짜는 1~31 사이 숫자여야 합니다.", "예: 25")
    return int(text)
