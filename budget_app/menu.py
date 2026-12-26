"""메뉴 화면: 명령어를 몰라도 번호나 이름으로 모든 기능을 쓸 수 있다."""
import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import cli, ui
from .decorators import handle_errors, print_error
from .errors import ValidationError
from .formatters import transaction_table
from .services import Criteria
from .validators import parse_amount, parse_category_name, parse_date, parse_month, parse_tags

WIDTH = 38
Action = Callable[["cli.App"], None]


@dataclass(frozen=True)
class MenuItem:
    key: str
    name: str
    action: Action


def title(text: str) -> None:
    print(f"\n[ {text} ]")
    print("-" * WIDTH)


def call(app: "cli.App", func: Callable[..., int], **values: Any) -> int:
    """메뉴에서 받은 값을 명령 함수에 그대로 전달한다 (로그/시간 측정 포함)."""
    return cli.run_command(app, argparse.Namespace(func=func, **values))


def choose(items: list[MenuItem], prompt: str) -> MenuItem | None:
    """번호 또는 메뉴 이름(띄어쓰기 무시)으로 고른다."""
    text = input(prompt).strip().replace(" ", "")
    for item in items:
        if text in (item.key, item.name.replace(" ", "")):
            return item
    return None


def submenu(app: "cli.App", heading: str, items: list[MenuItem]) -> None:
    title(heading)
    for item in items:
        print(f" {item.key}. {item.name}")
    print(" 0. 돌아가기")
    while True:
        text_items = [*items, MenuItem("0", "돌아가기", lambda _: None)]
        item = choose(text_items, "선택: ")
        if item:
            item.action(app)
            return
        print_error("없는 메뉴입니다.", "번호를 입력하세요.")


# ---------------------------------------------------------------- 거래
def add(app: "cli.App") -> None:
    title("거래 추가  (그만두려면 '취소')")
    call(app, cli.cmd_add)


def history(app: "cli.App") -> None:
    title("거래 내역 보기")
    limit = ui.ask("몇 건을 볼까요? (엔터=10): ", lambda s: cli.positive_or(s, 10))
    call(app, cli.cmd_list, limit=limit)


def pick_transaction(app: "cli.App") -> str:
    cli.show(app.transactions.latest(Criteria(), 10))
    print("\n번호는 뒤의 숫자만 입력해도 됩니다. (TX-000003 → 3)")
    while True:
        tx_id = cli.normalize_id(ui.read("거래 번호: "), "TX", 6)
        if any(t.id == tx_id for t in app.transactions.filtered(Criteria())):
            return tx_id
        print_error(f"없는 데이터입니다: {tx_id}", "위 목록의 번호를 입력하거나 '취소'를 입력하세요.")


def keep_or(parse: Callable[[str], Any]) -> Callable[[str], Any]:
    return lambda text: parse(text) if text else None


def edit(app: "cli.App") -> None:
    title("거래 수정  (그만두려면 '취소')")
    tx_id = pick_transaction(app)
    old = app.transactions.get(tx_id)
    print("\n바꾸지 않을 항목은 그냥 엔터를 누르세요.")
    new_date = ui.ask(f"날짜 [{old.date}]: ", keep_or(parse_date))
    new_type = ui.ask(
        f"구분 [{cli.type_label(old.type)}] (1.수입 2.지출): ", keep_or(ui.type_choice)
    )
    ui.show_categories(app.categories)
    category = ui.ask(f"카테고리 [{old.category}]: ", keep_or(app.categories.resolve))
    amount = ui.ask(f"금액 [{old.amount:,}]: ", keep_or(parse_amount))
    memo = ui.read(f"메모 [{old.memo or '없음'}] (지우려면 -): ")
    tags = ui.read(f"태그 [{', '.join(old.tags) or '없음'}] (지우려면 -): ")
    values = {
        "date": new_date,
        "type": new_type,
        "category": category,
        "amount": amount,
        "memo": "" if memo == "-" else memo or None,
        "tags": [] if tags == "-" else parse_tags(tags) if tags else None,
    }
    if all(value is None for value in values.values()):
        print("바뀐 항목이 없습니다.")
        return
    call(app, cli.cmd_update, id=tx_id, **values)


def delete(app: "cli.App") -> None:
    title("거래 삭제  (그만두려면 '취소')")
    tx_id = pick_transaction(app)
    print(transaction_table([app.transactions.get(tx_id)]))
    if ui.confirm("정말 삭제할까요?"):
        call(app, cli.cmd_delete, id=tx_id)
    else:
        print("삭제하지 않았습니다.")


def search(app: "cli.App") -> None:
    title("거래 검색  (조건이 없으면 엔터)")
    start = ui.ask("시작일 (예: 2026-12-01): ", keep_or(parse_date))
    end = ui.ask("종료일 (예: 2026-12-31): ", keep_or(parse_date))
    kind = ui.ask("구분 [1.수입  2.지출]: ", keep_or(ui.type_choice))
    ui.show_categories(app.categories)
    category = ui.ask("카테고리 (번호 또는 이름): ", keep_or(app.categories.resolve))
    keyword = ui.read("메모에 포함된 말: ") or None
    tag = ui.read("태그: ") or None
    call(app, cli.cmd_search, from_date=start, to_date=end, type=kind,
         category=category, q=keyword, tag=tag, limit=None)


# ---------------------------------------------------------------- 결산/예산
def summary(app: "cli.App") -> None:
    title("이번 달 결산")
    call(app, cli.cmd_summary, month=date.today().strftime("%Y-%m"), top=3)
    other = ui.ask("\n다른 달을 보려면 입력하세요 (예: 2026-11, 엔터=넘어가기): ",
                   keep_or(parse_month))
    if other:
        call(app, cli.cmd_summary, month=other, top=3)


def budget(app: "cli.App") -> None:
    title("이번 달 예산 설정  (그만두려면 '취소')")
    month = date.today().strftime("%Y-%m")
    current = app.budgets.get(month)
    print(f"{month} 현재 예산: {f'{current:,}원' if current else '없음'}")
    amount = ui.ask("새 예산 금액: ", parse_amount)
    call(app, cli.cmd_budget_set, month=month, amount=amount)


# ---------------------------------------------------------------- 카테고리
def category_list(app: "cli.App") -> None:
    ui.show_categories(app.categories)


def category_add(app: "cli.App") -> None:
    name = ui.ask("새 카테고리 이름: ", parse_category_name)
    call(app, cli.cmd_category_add, name=name)


def category_remove(app: "cli.App") -> None:
    ui.show_categories(app.categories)
    name = ui.ask("삭제할 카테고리 (번호 또는 이름): ", app.categories.resolve)
    replacement = None
    if app.categories.is_used(name):
        print(f"'{name}' 카테고리를 쓰는 내역이 있습니다. 옮길 카테고리를 골라 주세요.")
        replacement = ui.ask("옮길 카테고리 (번호 또는 이름): ", app.categories.resolve)
    elif not ui.confirm(f"'{name}' 카테고리를 삭제할까요?"):
        return
    call(app, cli.cmd_category_remove, name=name, replace=replacement)


def categories(app: "cli.App") -> None:
    submenu(app, "카테고리 관리", [
        MenuItem("1", "목록 보기", category_list),
        MenuItem("2", "추가", category_add),
        MenuItem("3", "삭제", category_remove),
    ])


# ---------------------------------------------------------------- 백업/파일/반복
def backup(app: "cli.App") -> None:
    title("데이터 백업")
    call(app, cli.cmd_backup, out_dir=None)


def import_csv(app: "cli.App") -> None:
    source = ui.read("가져올 CSV 파일 경로 (예: sample_import.csv): ")
    add_new = ui.confirm("없는 카테고리는 자동으로 등록할까요?")
    call(app, cli.cmd_import, source=Path(source), add_categories=add_new)


def export_csv(app: "cli.App") -> None:
    month = ui.ask_month()
    out = ui.read("저장할 파일 이름 (예: export.csv): ") or f"export_{month}.csv"
    call(app, cli.cmd_export, out=Path(out), month=month, from_date=None, to_date=None,
         excel=True)


def files(app: "cli.App") -> None:
    submenu(app, "파일 가져오기/내보내기", [
        MenuItem("1", "가져오기", import_csv),
        MenuItem("2", "내보내기", export_csv),
    ])


def rule_remove(app: "cli.App") -> None:
    call(app, cli.cmd_recurring_list)
    rule_id = cli.normalize_id(ui.read("삭제할 규칙 번호: "), "RC", 3)
    call(app, cli.cmd_recurring_remove, id=rule_id)


def recurring(app: "cli.App") -> None:
    submenu(app, "반복 내역 (월급/월세 등)", [
        MenuItem("1", "규칙 등록", lambda a: call(a, cli.cmd_recurring_add) and None),
        MenuItem("2", "규칙 목록", lambda a: call(a, cli.cmd_recurring_list) and None),
        MenuItem("3", "규칙 삭제", rule_remove),
        MenuItem("4", "이번 달 거래 만들기",
                 lambda a: call(a, cli.cmd_recurring_apply,
                                month=date.today().strftime("%Y-%m")) and None),
    ])


MENU: list[MenuItem] = [
    MenuItem("1", "거래 추가", add),
    MenuItem("2", "거래 내역 보기", history),
    MenuItem("3", "거래 수정", edit),
    MenuItem("4", "거래 삭제", delete),
    MenuItem("5", "이번 달 결산", summary),
    MenuItem("6", "이번 달 예산 설정", budget),
    MenuItem("7", "카테고리 관리", categories),
    MenuItem("8", "데이터 백업", backup),
    MenuItem("9", "거래 검색", search),
    MenuItem("10", "파일 가져오기/내보내기", files),
    MenuItem("11", "반복 내역", recurring),
    MenuItem("0", "종료", lambda _: None),
]


def draw() -> None:
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")  # 화면 지우기
    print("=" * WIDTH)
    print("          MY POCKET 용돈 기입장")
    print("=" * WIDTH)
    for item in MENU:
        print(f" {item.key:>2}. {item.name}")
    print("\n번호 또는 메뉴 이름을 입력하세요.")


@handle_errors
def run_action(action: Action, app: "cli.App") -> int:
    """메뉴 하나를 실행한다. 오류가 나도 프로그램은 끝나지 않고 메뉴로 돌아온다."""
    try:
        action(app)
    except ui.Cancelled:
        print("취소했습니다.")
    return 0


def run(app: "cli.App") -> int:
    while True:
        draw()
        try:
            item = choose(MENU, "메뉴: ")
            if item is None:
                print_error("없는 메뉴입니다.", "위에 보이는 번호나 이름을 입력하세요.")
            elif item.key == "0":
                break
            else:
                run_action(item.action, app)
            input("\n엔터를 누르면 메뉴로 돌아갑니다...")
        except (KeyboardInterrupt, EOFError):
            print()
            break
    print("이용해 주셔서 감사합니다.")
    return 0
