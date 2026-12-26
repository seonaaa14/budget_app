"""CLI 계층: 명령 해석, 대화형 입력, 결과 출력."""
import argparse
import calendar
import logging
import re
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, NoReturn, TypeVar

from . import ui
from .decorators import handle_errors, log_execution, logger, measure_time, print_error
from .errors import ValidationError
from .formatters import (
    category_grid,
    display_width,
    rule_table,
    transaction_table,
    type_label,
    won,
)
from .models import RecurringRule, Summary, Transaction
from .services import (
    BackupService,
    BudgetService,
    CategoryService,
    Criteria,
    CsvService,
    RecurringService,
    TransactionService,
)
from .storage import Storage
from .validators import (
    parse_amount,
    parse_category_name,
    parse_date,
    parse_day,
    parse_month,
    parse_tags,
    parse_type,
)

V = TypeVar("V")


class App:
    """서비스 객체들을 한 번 만들어 명령 함수에 전달한다."""

    def __init__(self, data_dir: Path) -> None:
        self.storage = Storage(data_dir)
        self.categories = CategoryService(self.storage)
        self.transactions = TransactionService(self.storage, self.categories)
        self.budgets = BudgetService(self.storage)
        self.recurring = RecurringService(self.storage, self.categories, self.transactions)
        self.csv = CsvService(self.storage, self.categories, self.transactions)
        self.backup = BackupService(self.storage)


# ---------------------------------------------------------------- 입력값 정리
def normalize_id(text: str, prefix: str, width: int) -> str:
    """'3' -> 'TX-000003', 'tx-000003' -> 'TX-000003'."""
    text = text.strip()
    return f"{prefix}-{int(text):0{width}d}" if text.isdecimal() else text.upper()


def positive_or(text: str, default: int) -> int:
    if not text:
        return default
    if not text.isdecimal() or int(text) <= 0:
        raise ValidationError("1 이상의 숫자를 입력하세요.")
    return int(text)


# ---------------------------------------------------------------- 명령 함수
def cmd_add(app: App, args: argparse.Namespace) -> int:
    tx_date = ui.ask_date()
    tx_type = ui.ask_type()
    category = ui.ask_category(app.categories)
    amount = ui.ask("금액 (예: 8000): ", parse_amount)
    memo = ui.read("메모 (없으면 엔터): ")
    tags = parse_tags(ui.read("태그 (쉼표로 구분, 없으면 엔터): "))
    saved = app.transactions.add(Transaction("", tx_type, tx_date, amount, category, memo, tags))
    print(f"\n[저장 완료] 거래 번호 {saved.id}")
    print(transaction_table([saved]))
    return 0


def show(items: list[Transaction]) -> None:
    if not items:
        print("데이터 없음")
        return
    print(transaction_table(items))
    print(f"총 {len(items)}건")


def cmd_list(app: App, args: argparse.Namespace) -> int:
    items = app.transactions.latest(Criteria(), args.limit)
    show(items)
    if items:
        income, expense = app.transactions.totals()
        print("-" * 38)
        print(f"전체 수입: {won(income)}")
        print(f"전체 지출: {won(expense)}")
        print(f"총 잔액  : {won(income - expense)}")
    return 0


def make_criteria(args: argparse.Namespace, category: str | None = None) -> Criteria:
    start, end = args.from_date, args.to_date
    if start and end and start > end:
        raise ValidationError("시작일이 종료일보다 늦습니다.", "--from 과 --to 를 확인하세요.")
    return Criteria(
        date_from=start,
        date_to=end,
        month=getattr(args, "month", None),
        category=category,
        type=getattr(args, "type", None),
        keyword=getattr(args, "q", None),
        tag=getattr(args, "tag", None),
    )


def cmd_search(app: App, args: argparse.Namespace) -> int:
    category = app.categories.resolve(args.category) if args.category else None
    show(app.transactions.latest(make_criteria(args, category), args.limit))
    return 0


def print_summary(summary: Summary, top: int) -> None:
    line = "-" * 38
    print(f"\n{line}\n  {summary.month} 결산\n{line}")
    if summary.count == 0:
        print("  데이터 없음")
    else:
        rows = (("총 수입", summary.income), ("총 지출", summary.expense), ("잔액", summary.balance))
        for label, amount in rows:
            gap = " " * (10 - display_width(label))
            print(f"  {label}{gap}{won(amount):>16}")
    percent = summary.usage_percent
    if summary.budget is not None and percent is not None:
        filled = min(20, int(percent // 5))
        print(f"\n  예산 {won(summary.budget)} 중 {percent:.1f}% 사용")
        print(f"  [{'#' * filled}{'.' * (20 - filled)}]")
        left = summary.budget - summary.expense
        if left < 0:
            print(f"  [경고] 예산을 {won(-left)} 초과했습니다!")
        else:
            print(f"  남은 예산: {won(left)}")
            if percent >= 80:
                print("  [주의] 예산의 80% 이상을 사용했습니다.")
            today = date.today()
            if summary.month == today.strftime("%Y-%m"):
                days = calendar.monthrange(today.year, today.month)[1] - today.day + 1
                print(f"  남은 {days}일 동안 하루 {won(left // days)}씩 쓸 수 있어요.")
    if summary.top_expenses:
        print(f"\n  지출이 많은 카테고리 (상위 {top}개)")
        for rank, (category, total) in enumerate(summary.top_expenses, start=1):
            gap = " " * max(1, 12 - display_width(category))
            print(f"  {rank}위  {category}{gap}{won(total):>12}")
    print(line)


def cmd_summary(app: App, args: argparse.Namespace) -> int:
    print_summary(app.budgets.summarize(args.month, args.top), args.top)
    return 0


def cmd_budget_set(app: App, args: argparse.Namespace) -> int:
    budget = app.budgets.set(args.month, args.amount)
    print(f"[저장 완료] {budget.month} 예산 {won(budget.amount)}")
    return 0


def cmd_budget_show(app: App, args: argparse.Namespace) -> int:
    budgets = [b for b in app.budgets.all() if args.month in (None, b.month)]
    if not budgets:
        print("설정된 예산이 없습니다.")
    for budget in budgets:
        print(f"{budget.month} 예산 {won(budget.amount)}")
    return 0


def cmd_category_add(app: App, args: argparse.Namespace) -> int:
    if args.name is None:
        name = app.categories.add(ui.ask("카테고리 이름: ", parse_category_name))
    else:
        name = app.categories.add(args.name)
    print(f"[저장 완료] 카테고리 '{name}'")
    return 0


def cmd_category_list(app: App, args: argparse.Namespace) -> int:
    print(category_grid(app.categories.names()))
    return 0


def cmd_category_remove(app: App, args: argparse.Namespace) -> int:
    text = args.name if args.name is not None else ui.read("삭제할 카테고리 (번호 또는 이름): ")
    name = app.categories.resolve(text)
    replacement = app.categories.resolve(args.replace) if args.replace else None
    changed = app.categories.remove(name, replacement)
    moved = f" ({changed}건을 '{replacement}'(으)로 옮김)" if changed else ""
    print(f"[삭제 완료] 카테고리 '{name}'{moved}")
    return 0


def cmd_update(app: App, args: argparse.Namespace) -> int:
    fields = ("date", "type", "category", "amount", "memo", "tags")
    changes: dict[str, Any] = {
        name: getattr(args, name) for name in fields if getattr(args, name) is not None
    }
    if not changes:
        raise ValidationError("수정할 항목이 없습니다.", "예: update --id 1 --amount 12000")
    if "category" in changes:
        changes["category"] = app.categories.resolve(changes["category"])
    updated = app.transactions.update(normalize_id(args.id, "TX", 6), changes)
    print(f"\n[수정 완료] 거래 번호 {updated.id}")
    print(transaction_table([updated]))
    return 0


def cmd_delete(app: App, args: argparse.Namespace) -> int:
    tx_id = normalize_id(args.id, "TX", 6)
    app.transactions.delete(tx_id)
    print(f"[삭제 완료] 거래 번호 {tx_id}")
    return 0


def cmd_import(app: App, args: argparse.Namespace) -> int:
    result = app.csv.import_file(args.source, args.add_categories)
    for message in result.errors:
        print(f"[건너뜀] {message}", file=sys.stderr)
    print(f"[완료] 가져옴 {result.imported}건, 건너뜀 {result.skipped}건")
    return 1 if result.skipped and not result.imported else 0


def cmd_export(app: App, args: argparse.Namespace) -> int:
    if not (args.month or args.from_date or args.to_date):
        raise ValidationError("내보낼 기간 조건이 필요합니다.", "--month 또는 --from/--to 를 지정하세요.")
    count = app.csv.export_file(args.out, make_criteria(args), args.excel)
    print(f"[완료] {args.out} 파일에 {count}건 저장")
    return 0


def cmd_backup(app: App, args: argparse.Namespace) -> int:
    print(f"[백업 완료] {app.backup.create(args.out_dir)}")
    return 0


def cmd_recurring_add(app: App, args: argparse.Namespace) -> int:
    rule_type = ui.ask_type()
    category = ui.ask_category(app.categories)
    amount = ui.ask("금액: ", parse_amount)
    day = ui.ask("매월 며칠 (1~31): ", parse_day)
    start = ui.ask("시작 월 (예: 2026-12, 엔터=이번 달): ", ui.month_or_current)
    memo = ui.read("메모 (없으면 엔터): ")
    tags = parse_tags(ui.read("태그 (쉼표로 구분, 없으면 엔터): "))
    rule = app.recurring.add(
        RecurringRule("", rule_type, day, amount, category, start, memo, tags)
    )
    print(f"[저장 완료] 반복 규칙 번호 {rule.id}")
    return 0


def cmd_recurring_list(app: App, args: argparse.Namespace) -> int:
    rules = app.recurring.rules()
    print(rule_table(rules) if rules else "데이터 없음")
    return 0


def cmd_recurring_remove(app: App, args: argparse.Namespace) -> int:
    rule_id = normalize_id(args.id, "RC", 3)
    app.recurring.remove(rule_id)
    print(f"[삭제 완료] 반복 규칙 {rule_id} (이미 만들어진 거래는 유지)")
    return 0


def cmd_recurring_apply(app: App, args: argparse.Namespace) -> int:
    created, skipped = app.recurring.apply(args.month)
    print(f"[완료] {args.month}: 새로 만듦 {created}건, 이미 있음 {skipped}건")
    return 0


# ---------------------------------------------------------------- 명령 정의
ARGPARSE_KOREAN: tuple[tuple[str, str], ...] = (
    (r"the following arguments are required: (.*)", r"필수 항목이 빠졌습니다: \1"),
    (r"argument (\S+): invalid choice: '?([^' ]*)'?.*", r"'\2' 은(는) 없는 명령입니다"),
    (r"unrecognized arguments: (.*)", r"알 수 없는 입력입니다: \1"),
    (r"argument (\S+): expected one argument", r"\1 뒤에 값을 입력하세요"),
    (r"argument (\S+): (.*)", r"\1: \2"),
)


def translate(message: str) -> str:
    for pattern, replacement in ARGPARSE_KOREAN:
        if re.fullmatch(pattern, message):
            return re.sub(pattern, replacement, message)
    return "입력한 옵션을 확인하세요"


class KoreanHelp(argparse.HelpFormatter):
    def add_usage(self, usage: Any, actions: Any, groups: Any, prefix: str | None = None) -> None:
        super().add_usage(usage, actions, groups, "사용법: " if prefix is None else prefix)


class Parser(argparse.ArgumentParser):
    """-help/--help 를 지원하고, 도움말과 오류를 한국어로 출력한다."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        kwargs.setdefault("formatter_class", KoreanHelp)
        super().__init__(add_help=False, **kwargs)
        self._positionals.title = "항목"
        self._optionals.title = "옵션"
        self.add_argument("-h", "-help", "--help", action="help", help="사용 방법 출력")
        self.add_argument(
            "--data-dir", "-data-dir", type=Path, default=argparse.SUPPRESS,
            metavar="폴더", help="데이터 폴더 (기본: ./data)",
        )

    def error(self, message: str) -> NoReturn:
        print_error(translate(message), f"{self.prog} -help 로 사용법을 확인하세요.")
        raise SystemExit(2)


def typed(parse: Callable[[str], V]) -> Callable[[str], V]:
    """검증 함수를 argparse 의 type= 으로 쓸 수 있게 감싼다."""

    def convert(text: str) -> V:
        try:
            return parse(text)
        except ValidationError as error:
            raise argparse.ArgumentTypeError(f"{error.message} {error.hint}") from None

    return convert


def positive(text: str) -> int:
    if not text.isdecimal() or int(text) <= 0:
        raise argparse.ArgumentTypeError("1 이상의 정수를 입력하세요.")
    return int(text)


def option(parser: argparse.ArgumentParser, name: str, **kwargs: Any) -> None:
    """--name 과 -name 두 표기를 모두 받는다."""
    if kwargs.get("action") != "store_true":
        kwargs.setdefault("metavar", "값")
    parser.add_argument(f"--{name}", f"-{name}", **kwargs)


def build_parser() -> Parser:
    parser = Parser(prog="python -m budget_app", description="대학생용 용돈 기입장 (명령 없이 실행하면 메뉴 화면)")
    commands = parser.add_subparsers(title="명령", metavar="<명령>", parser_class=Parser)

    def command(group: Any, name: str, help_text: str,
                func: Callable[[App, argparse.Namespace], int] | None = None) -> Parser:
        sub: Parser = group.add_parser(name, help=help_text, description=help_text)
        if func:
            sub.set_defaults(func=func)
        return sub

    def group_of(name: str, help_text: str) -> Any:
        sub = command(commands, name, help_text)
        sub.set_defaults(help_parser=sub)
        return sub.add_subparsers(title="하위 명령", metavar="<동작>", parser_class=Parser)

    def date_range(sub: Parser) -> None:
        option(sub, "from", dest="from_date", type=typed(parse_date), help="시작일 연-월-일")
        option(sub, "to", dest="to_date", type=typed(parse_date), help="종료일 연-월-일")

    command(commands, "add", "거래 추가 (대화형)", cmd_add)

    p = command(commands, "list", "최신순 거래 목록", cmd_list)
    option(p, "limit", type=positive, default=10, help="출력 건수 (기본 10)")

    p = command(commands, "search", "거래 검색", cmd_search)
    date_range(p)
    option(p, "category", help="카테고리")
    option(p, "type", type=typed(parse_type), help="수입/지출")
    p.add_argument("-q", "--q", metavar="값", help="메모 키워드")
    option(p, "tag", help="태그")
    option(p, "limit", type=positive, default=None, help="최대 출력 건수 (기본: 전체)")

    p = command(commands, "summary", "월별 요약", cmd_summary)
    option(p, "month", required=True, type=typed(parse_month), help="연-월")
    option(p, "top", type=positive, default=3, help="지출 상위 카테고리 개수 (기본 3)")

    group = group_of("budget", "예산 설정/조회")
    p = command(group, "set", "월 예산 저장", cmd_budget_set)
    option(p, "month", required=True, type=typed(parse_month), help="연-월")
    option(p, "amount", required=True, type=typed(parse_amount), help="예산 금액")
    p = command(group, "show", "예산 조회", cmd_budget_show)
    option(p, "month", type=typed(parse_month), help="연-월 (생략 시 전체)")

    group = group_of("category", "카테고리 관리")
    p = command(group, "add", "카테고리 추가", cmd_category_add)
    p.add_argument("name", nargs="?", metavar="카테고리", help="생략하면 대화형 입력")
    command(group, "list", "카테고리 목록", cmd_category_list)
    p = command(group, "remove", "카테고리 삭제", cmd_category_remove)
    p.add_argument("name", nargs="?", metavar="카테고리", help="생략하면 대화형 입력")
    option(p, "replace", help="사용 중일 때 옮길 대체 카테고리")

    p = command(commands, "update", "거래 수정 (옵션 방식)", cmd_update)
    option(p, "id", required=True, help="거래 번호")
    option(p, "date", type=typed(parse_date), help="연-월-일")
    option(p, "type", type=typed(parse_type), help="수입/지출")
    option(p, "category", help="카테고리")
    option(p, "amount", type=typed(parse_amount), help="금액")
    option(p, "memo", help='메모 ("" 이면 삭제)')
    option(p, "tags", type=parse_tags, help='쉼표 구분 ("" 이면 삭제)')

    p = command(commands, "delete", "거래 삭제", cmd_delete)
    option(p, "id", required=True, help="거래 번호")

    p = command(commands, "import", "CSV 가져오기", cmd_import)
    option(p, "from", dest="source", required=True, type=Path, help="CSV 파일")
    option(p, "add-categories", action="store_true", help="없는 카테고리를 자동 등록")

    p = command(commands, "export", "CSV 내보내기", cmd_export)
    option(p, "out", required=True, type=Path, help="저장할 CSV 파일")
    option(p, "month", type=typed(parse_month), help="연-월")
    date_range(p)
    option(p, "excel", action="store_true", help="엑셀에서 한글이 깨지지 않게 BOM 추가")

    p = command(commands, "backup", "데이터 백업 (zip)", cmd_backup)
    option(p, "out-dir", type=Path, help="백업 폴더 (기본: 데이터폴더/backups)")

    group = group_of("recurring", "반복 내역 (월급/월세 등)")
    command(group, "add", "반복 규칙 등록 (대화형)", cmd_recurring_add)
    command(group, "list", "반복 규칙 목록", cmd_recurring_list)
    p = command(group, "remove", "반복 규칙 삭제", cmd_recurring_remove)
    option(p, "id", required=True, help="규칙 번호")
    p = command(group, "apply", "해당 월 거래 자동 생성", cmd_recurring_apply)
    option(p, "month", required=True, type=typed(parse_month), help="연-월")

    return parser


# ---------------------------------------------------------------- 실행
def setup_logging(data_dir: Path) -> logging.Handler:
    handler = logging.FileHandler(data_dir / "app.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return handler


@log_execution
@measure_time
def run_command(app: App, args: argparse.Namespace) -> int:
    func: Callable[[App, argparse.Namespace], int] = args.func
    return func(app, args)


def run_interactive(app: App, args: argparse.Namespace) -> int:
    try:
        return run_command(app, args)
    except ui.Cancelled:
        print("취소했습니다.")
        return 0


@handle_errors
def execute(args: argparse.Namespace) -> int:
    app = App(getattr(args, "data_dir", Path("data")))
    created = app.storage.initialize()
    if created:
        print(f"[안내] 저장 파일을 새로 만들었습니다: {app.storage.data_dir} ({', '.join(created)})")
    handler = setup_logging(app.storage.data_dir)
    try:
        if app.categories.ensure_defaults():
            print("[안내] 기본 카테고리를 등록했습니다.")
        if not hasattr(args, "func"):
            from .menu import run  # menu 가 cli 를 불러 쓰므로 여기서 불러온다

            return run(app)
        return run_interactive(app, args)
    finally:
        logger.removeHandler(handler)
        handler.close()


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func") and hasattr(args, "help_parser"):
        args.help_parser.print_help()
        return 0
    return execute(args)
