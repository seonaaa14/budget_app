"""데이터 구조(모델). 파일 형식(dict)과 객체 사이의 변환을 담당한다."""
from dataclasses import asdict, dataclass, field
from typing import Any

from .validators import parse_amount, parse_date, parse_day, parse_month, parse_type


@dataclass(frozen=True)
class Transaction:
    """거래 한 건. frozen=True 이므로 수정할 때는 dataclasses.replace 로 새로 만든다."""

    id: str
    type: str
    date: str
    amount: int
    category: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)
    recurring_key: str = ""  # 반복 내역으로 생성된 경우 "RC-001:2024-01"

    @property
    def month(self) -> str:
        return self.date[:7]

    def sort_key(self) -> tuple[str, int, str]:
        """최신순 정렬 기준: 날짜, 같은 날짜면 나중에 만든 id."""
        return (self.date, len(self.id), self.id)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Transaction":
        return cls(
            id=str(data["id"]),
            type=parse_type(str(data["type"])),
            date=parse_date(str(data["date"])),
            amount=parse_amount(str(data["amount"])),
            category=str(data["category"]),
            memo=str(data.get("memo", "")),
            tags=[str(t) for t in data.get("tags", [])],
            recurring_key=str(data.get("recurring_key", "")),
        )


@dataclass(frozen=True)
class Category:
    name: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Category":
        return cls(str(data["name"]))


@dataclass(frozen=True)
class Budget:
    month: str
    amount: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Budget":
        return cls(parse_month(str(data["month"])), parse_amount(str(data["amount"])))


@dataclass(frozen=True)
class RecurringRule:
    """월급/월세처럼 매달 반복되는 내역의 규칙."""

    id: str
    type: str
    day: int
    amount: int
    category: str
    start_month: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RecurringRule":
        return cls(
            id=str(data["id"]),
            type=parse_type(str(data["type"])),
            day=parse_day(str(data["day"])),
            amount=parse_amount(str(data["amount"])),
            category=str(data["category"]),
            start_month=parse_month(str(data["start_month"])),
            memo=str(data.get("memo", "")),
            tags=[str(t) for t in data.get("tags", [])],
        )


@dataclass(frozen=True)
class Summary:
    month: str
    count: int
    income: int
    expense: int
    top_expenses: list[tuple[str, int]]
    budget: int | None

    @property
    def balance(self) -> int:
        return self.income - self.expense

    @property
    def usage_percent(self) -> float | None:
        return None if self.budget is None else self.expense / self.budget * 100
