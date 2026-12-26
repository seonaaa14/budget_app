"""화면 출력 형식. 한글은 폭이 2칸이므로 표시 폭을 계산해 정렬한다."""
import unicodedata
from collections.abc import Sequence

from .models import RecurringRule, Transaction


def display_width(text: str) -> int:
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1
        for c in text
    )


def clean(text: str) -> str:
    """줄바꿈/제어문자가 표를 깨지 않도록 공백으로 바꾼다."""
    return "".join(c if c.isprintable() else " " for c in text)


def table(headers: Sequence[str], rows: Sequence[Sequence[str]], right: set[int]) -> str:
    cells = [[clean(c) for c in row] for row in (headers, *rows)]
    widths = [max(display_width(row[i]) for row in cells) for i in range(len(headers))]

    def render(row: Sequence[str]) -> str:
        parts = []
        for i, cell in enumerate(row):
            space = " " * (widths[i] - display_width(cell))
            parts.append(space + cell if i in right else cell + space)
        return " | ".join(parts).rstrip()

    divider = "-+-".join("-" * w for w in widths)
    return "\n".join([render(cells[0]), divider, *map(render, cells[1:])])


def won(amount: int) -> str:
    return f"{amount:,}원"


def type_label(value: str) -> str:
    return "수입" if value == "income" else "지출"


def signed(t: Transaction) -> str:
    return f"{'+' if t.type == 'income' else '-'}{won(t.amount)}"


def category_grid(names: Sequence[str], columns: int = 4) -> str:
    """'번호. 이름'을 여러 열로 정렬한다."""
    cells = [f"{number:>2}. {clean(name)}" for number, name in enumerate(names, start=1)]
    width = max((display_width(c) for c in cells), default=0) + 3
    rows = [cells[i:i + columns] for i in range(0, len(cells), columns)]
    return "\n".join(
        "".join(c + " " * (width - display_width(c)) for c in row).rstrip() for row in rows
    )


def transaction_table(items: Sequence[Transaction]) -> str:
    headers = ["번호", "날짜", "구분", "카테고리", "금액", "메모"]
    rows = [
        [t.id, t.date, type_label(t.type), t.category, signed(t), t.memo] for t in items
    ]
    if any(t.tags for t in items):  # 태그가 하나도 없으면 열을 숨긴다
        headers.append("태그")
        for row, t in zip(rows, items):
            row.append(", ".join(t.tags))
    return table(headers, rows, right={4})


def rule_table(rules: Sequence[RecurringRule]) -> str:
    return table(
        ["번호", "매월", "구분", "카테고리", "금액", "시작월", "메모"],
        [
            [r.id, f"{r.day}일", type_label(r.type), r.category, won(r.amount), r.start_month, r.memo]
            for r in rules
        ],
        right={1, 4},
    )
