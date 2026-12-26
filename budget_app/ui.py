"""화면 입력 도우미: 안내문을 보여주고 올바른 값을 받을 때까지 묻는다."""
from collections.abc import Callable
from datetime import date
from typing import TypeVar

from .decorators import print_error
from .errors import ValidationError
from .formatters import category_grid
from .services import CategoryService
from .validators import parse_date, parse_month, parse_type

V = TypeVar("V")
CANCEL_WORDS = ("취소", "q")
YES_WORDS = ("예", "네", "y", "yes", "ㅇ")


class Cancelled(Exception):
    """사용자가 입력 도중 '취소'를 선택함."""


def read(prompt: str) -> str:
    text = input(prompt).strip()
    if text.lower() in CANCEL_WORDS:
        raise Cancelled
    return text


def ask(prompt: str, parse: Callable[[str], V]) -> V:
    while True:
        try:
            return parse(read(prompt))
        except ValidationError as error:
            print_error(error.message, error.hint)


def confirm(question: str) -> bool:
    return read(f"{question} (예/아니오): ").lower() in YES_WORDS


def date_or_today(text: str) -> str:
    return parse_date(text) if text else date.today().isoformat()


def month_or_current(text: str) -> str:
    return parse_month(text) if text else date.today().strftime("%Y-%m")


def type_choice(text: str) -> str:
    return parse_type({"1": "수입", "2": "지출"}.get(text, text))


def ask_date() -> str:
    return ask(f"날짜 (예: {date.today().isoformat()}, 엔터=오늘): ", date_or_today)


def ask_month() -> str:
    return ask("월 (예: 2026-12, 엔터=이번 달): ", month_or_current)


def ask_type() -> str:
    return ask("구분 [1.수입  2.지출]: ", type_choice)


def show_categories(categories: CategoryService) -> None:
    print("\n" + category_grid(categories.names()))


def ask_category(categories: CategoryService) -> str:
    show_categories(categories)
    while True:
        text = read("카테고리 (번호 또는 이름): ")
        try:
            return categories.resolve(text)
        except ValidationError as error:
            print_error(error.message, error.hint)
        if text and not text.isdecimal() and confirm(f"'{text}' 카테고리를 새로 등록할까요?"):
            try:
                return categories.add(text)
            except ValidationError as error:
                print_error(error.message, error.hint)
