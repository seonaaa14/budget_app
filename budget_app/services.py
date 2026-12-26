"""서비스 계층: 가계부의 업무 규칙. input()/print() 를 쓰지 않는다."""
import calendar
import csv
import heapq
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import AppError, DataFileError, NotFoundError, ValidationError
from .models import Budget, Category, RecurringRule, Summary, Transaction
from .storage import Storage, atomic_write
from .validators import (
    parse_amount,
    parse_category_name,
    parse_date,
    parse_tags,
    parse_type,
)

DEFAULT_CATEGORIES: tuple[str, ...] = (
    "식비", "카페", "교통", "월세", "통신", "교재", "문화", "쇼핑", "용돈", "알바", "장학금", "기타",
)
CSV_COLUMNS: tuple[str, ...] = ("date", "type", "category", "amount", "memo", "tags")
CSV_REQUIRED: tuple[str, ...] = ("date", "type", "category", "amount")


@dataclass(frozen=True)
class Criteria:
    """검색/내보내기 조건. None 이면 그 조건은 검사하지 않는다."""

    date_from: str | None = None
    date_to: str | None = None
    month: str | None = None
    category: str | None = None
    type: str | None = None
    keyword: str | None = None
    tag: str | None = None

    def matches(self, tx: Transaction) -> bool:
        return (
            (self.date_from is None or tx.date >= self.date_from)
            and (self.date_to is None or tx.date <= self.date_to)
            and (self.month is None or tx.month == self.month)
            and (self.category is None or tx.category == self.category)
            and (self.type is None or tx.type == self.type)
            and (self.keyword is None or self.keyword.casefold() in tx.memo.casefold())
            and (self.tag is None or self.tag in tx.tags)
        )


class CategoryService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def names(self) -> list[str]:
        return [c.name for c in self.storage.categories.stream()]

    def ensure_defaults(self) -> bool:
        """카테고리 파일이 비어 있으면 기본 카테고리를 만든다 (요구사항 안 A)."""
        if self.names():
            return False
        self.storage.categories.rewrite(Category(n) for n in DEFAULT_CATEGORIES)
        return True

    def resolve(self, text: str) -> str:
        """화면 입력용: 목록 번호 또는 이름을 카테고리 이름으로 바꾼다."""
        text, names = text.strip(), self.names()
        if text not in names and text.isdecimal():
            if 1 <= int(text) <= len(names):
                return names[int(text) - 1]
            raise ValidationError(f"없는 카테고리 번호입니다: {text}", f"1~{len(names)} 사이를 입력하세요.")
        return self.require(text)

    def is_used(self, name: str) -> bool:
        return any(t.category == name for t in self.storage.transactions.stream()) or any(
            r.category == name for r in self.storage.recurring.stream()
        )

    def require(self, name: str) -> str:
        name = name.strip()
        if name not in self.names():
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: '{name}'",
                f"카테고리 관리에서 등록하세요. 현재: {', '.join(self.names())}",
            )
        return name

    def add(self, name: str) -> str:
        name = parse_category_name(name)
        if name in self.names():
            raise ValidationError(f"이미 있는 카테고리입니다: '{name}'", "카테고리 목록을 확인하세요.")
        self.storage.categories.append(Category(name))
        return name

    def remove(self, name: str, replacement: str | None = None) -> int:
        """카테고리를 삭제한다. 사용 중이면 대체 카테고리가 필요하다. 변경 건수를 돌려준다."""
        name = self.require(name)
        used_tx = sum(1 for t in self.storage.transactions.stream() if t.category == name)
        used_rule = sum(1 for r in self.storage.recurring.stream() if r.category == name)
        if used_tx or used_rule:
            if replacement is None:
                raise ValidationError(
                    f"'{name}' 카테고리는 사용 중이라 삭제할 수 없습니다 "
                    f"(거래 {used_tx}건, 반복 규칙 {used_rule}건).",
                    f"옮길 카테고리를 함께 지정하세요. 예: category remove {name} --replace 기타",
                )
            replacement = self.require(replacement)
            if replacement == name:
                raise ValidationError("대체 카테고리가 삭제 대상과 같습니다.", "다른 카테고리를 지정하세요.")
            # 참조를 먼저 바꾸고 카테고리는 마지막에 지운다: 중간에 멈춰도 없는 카테고리를 가리키지 않는다
            self.storage.transactions.rewrite(
                replace(t, category=replacement) if t.category == name else t
                for t in self.storage.transactions.stream()
            )
            self.storage.recurring.rewrite(
                replace(r, category=replacement) if r.category == name else r
                for r in self.storage.recurring.stream()
            )
        self.storage.categories.rewrite(
            c for c in self.storage.categories.stream() if c.name != name
        )
        return used_tx + used_rule


class TransactionService:
    def __init__(self, storage: Storage, categories: CategoryService) -> None:
        self.storage = storage
        self.categories = categories

    def _last_number(self) -> int:
        numbers = (
            int(t.id[3:])
            for t in self.storage.transactions.stream()
            if t.id.startswith("TX-") and t.id[3:].isdigit()
        )
        return max(self.storage.load_counter("last_tx"), max(numbers, default=0))

    def add(self, draft: Transaction) -> Transaction:
        """id 가 비어 있는 draft 에 id 를 붙여 저장한다."""
        self.categories.require(draft.category)
        number = self._last_number() + 1
        saved = replace(draft, id=f"TX-{number:06d}")
        self.storage.save_counter("last_tx", number)  # 번호를 먼저 기록해야 중복이 안 생긴다
        self.storage.transactions.append(saved)
        return saved

    def add_many(self, drafts: Iterable[Transaction]) -> int:
        """여러 건을 한 번의 원자적 교체로 저장한다 (전부 반영되거나 전부 취소)."""
        start = self._last_number()
        number = start

        def merged() -> Iterator[Transaction]:
            nonlocal number
            yield from self.storage.transactions.stream()
            for draft in drafts:
                number += 1
                yield replace(draft, id=f"TX-{number:06d}")
            self.storage.save_counter("last_tx", number)

        self.storage.transactions.rewrite(merged())
        return number - start

    def get(self, tx_id: str) -> Transaction:
        for tx in self.storage.transactions.stream():
            if tx.id == tx_id:
                return tx
        raise NotFoundError(f"없는 데이터입니다: {tx_id}", "거래 내역에서 번호를 확인하세요.")

    def update(self, tx_id: str, changes: dict[str, Any]) -> Transaction:
        current = self.get(tx_id)
        if "category" in changes:
            changes["category"] = self.categories.require(changes["category"])
        updated = replace(current, **changes)
        self.storage.transactions.rewrite(
            updated if t.id == tx_id else t for t in self.storage.transactions.stream()
        )
        return updated

    def delete(self, tx_id: str) -> None:
        self.get(tx_id)
        self.storage.transactions.rewrite(
            t for t in self.storage.transactions.stream() if t.id != tx_id
        )

    def filtered(self, criteria: Criteria) -> Iterator[Transaction]:
        """조건에 맞는 거래를 저장 순서대로 흘려보낸다."""
        return (t for t in self.storage.transactions.stream() if criteria.matches(t))

    def totals(self) -> tuple[int, int]:
        """전체 거래의 (총 수입, 총 지출). 한 건씩 읽으며 더한다."""
        income = expense = 0
        for tx in self.storage.transactions.stream():
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
        return income, expense

    def latest(self, criteria: Criteria, limit: int | None) -> list[Transaction]:
        """최신순 결과. limit 이 있으면 메모리에는 최대 limit 건만 유지된다."""
        matches = self.filtered(criteria)
        if limit is None:
            return sorted(matches, key=Transaction.sort_key, reverse=True)
        return heapq.nlargest(limit, matches, key=Transaction.sort_key)


class BudgetService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def set(self, month: str, amount: int) -> Budget:
        budget = Budget(month, amount)
        others = [b for b in self.storage.budgets.stream() if b.month != month]
        self.storage.budgets.rewrite(sorted([*others, budget], key=lambda b: b.month))
        return budget

    def get(self, month: str) -> int | None:
        return next((b.amount for b in self.storage.budgets.stream() if b.month == month), None)

    def all(self) -> list[Budget]:
        return list(self.storage.budgets.stream())

    def summarize(self, month: str, top: int) -> Summary:
        count = income = expense = 0
        by_category: defaultdict[str, int] = defaultdict(int)
        for tx in self.storage.transactions.stream():
            if tx.month != month:
                continue
            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
                by_category[tx.category] += tx.amount
        ranking = sorted(by_category.items(), key=lambda item: (-item[1], item[0]))[:top]
        return Summary(month, count, income, expense, ranking, self.get(month))


class RecurringService:
    def __init__(
        self, storage: Storage, categories: CategoryService, transactions: TransactionService
    ) -> None:
        self.storage = storage
        self.categories = categories
        self.transactions = transactions

    def rules(self) -> list[RecurringRule]:
        return list(self.storage.recurring.stream())

    def add(self, draft: RecurringRule) -> RecurringRule:
        self.categories.require(draft.category)
        number = self.storage.load_counter("last_rule")
        for rule in self.rules():
            number = max(number, int(rule.id[3:]))
        saved = replace(draft, id=f"RC-{number + 1:03d}")
        self.storage.save_counter("last_rule", number + 1)
        self.storage.recurring.append(saved)
        return saved

    def remove(self, rule_id: str) -> None:
        rules = self.rules()
        if all(r.id != rule_id for r in rules):
            raise NotFoundError(f"없는 반복 규칙입니다: {rule_id}", "규칙 목록에서 번호를 확인하세요.")
        self.storage.recurring.rewrite(r for r in rules if r.id != rule_id)

    def apply(self, month: str) -> tuple[int, int]:
        """해당 월의 반복 내역을 생성한다. (생성 건수, 이미 있어 건너뛴 건수)"""
        year, month_number = int(month[:4]), int(month[5:])
        last_day = calendar.monthrange(year, month_number)[1]
        existing = {t.recurring_key for t in self.storage.transactions.stream() if t.recurring_key}
        drafts: list[Transaction] = []
        skipped = 0
        for rule in self.rules():
            if month < rule.start_month:
                continue
            key = f"{rule.id}:{month}"
            if key in existing:
                skipped += 1
                continue
            self.categories.require(rule.category)
            day = min(rule.day, last_day)  # 31일 규칙은 2월에 말일로 처리
            drafts.append(
                Transaction(
                    "", rule.type, f"{month}-{day:02d}", rule.amount,
                    rule.category, rule.memo, list(rule.tags), key,
                )
            )
        return (self.transactions.add_many(drafts) if drafts else 0), skipped


@dataclass
class ImportResult:
    imported: int
    skipped: int
    errors: list[str]


class CsvService:
    MAX_ERRORS_SHOWN = 10

    def __init__(
        self, storage: Storage, categories: CategoryService, transactions: TransactionService
    ) -> None:
        self.storage = storage
        self.categories = categories
        self.transactions = transactions

    def import_file(self, source: Path, add_categories: bool = False) -> ImportResult:
        if not source.is_file():
            raise NotFoundError(f"가져올 파일이 없습니다: {source}", "파일 경로를 확인하세요.")
        result = ImportResult(0, 0, [])
        known = set(self.categories.names())
        new_categories: list[str] = []

        def drafts() -> Iterator[Transaction]:
            # utf-8-sig: 엑셀이 붙이는 BOM 이 있어도, 없어도 읽을 수 있다
            with source.open("r", encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                header = [h.strip() for h in (reader.fieldnames or [])]
                missing = [c for c in CSV_REQUIRED if c not in header]
                if missing:
                    raise ValidationError(
                        f"CSV 헤더에 필수 열이 없습니다: {', '.join(missing)}",
                        f"첫 줄 예: {','.join(CSV_COLUMNS)}",
                    )
                reader.fieldnames = header
                for row in reader:
                    try:
                        category = (row["category"] or "").strip()
                        draft = Transaction(
                            "",
                            parse_type(row["type"] or ""),
                            parse_date(row["date"] or ""),
                            parse_amount(row["amount"] or ""),
                            category,
                            (row.get("memo") or "").strip(),
                            parse_tags(row.get("tags") or ""),
                        )
                        if category not in known:
                            if not add_categories:
                                self.categories.require(category)
                            new_categories.append(parse_category_name(category))
                            known.add(category)
                    except AppError as error:
                        result.skipped += 1
                        if len(result.errors) < self.MAX_ERRORS_SHOWN:
                            result.errors.append(f"{reader.line_num}번째 줄: {error.message}")
                        continue
                    yield draft
            # 거래보다 카테고리를 먼저 저장해야 없는 카테고리를 가리키지 않는다
            for name in new_categories:
                self.categories.add(name)

        try:
            result.imported = self.transactions.add_many(drafts())
        except UnicodeDecodeError:
            raise ValidationError(
                "CSV 파일이 UTF-8 이 아닙니다.", "엑셀에서 'CSV UTF-8' 형식으로 다시 저장하세요."
            ) from None
        except csv.Error:
            raise ValidationError("CSV 형식이 손상되었습니다.", "따옴표와 쉼표를 확인하세요.") from None
        return result

    def export_file(self, target: Path, criteria: Criteria, excel: bool = False) -> int:
        if target.resolve().is_relative_to(self.storage.data_dir.resolve()):
            raise ValidationError(
                "데이터 폴더 안으로는 내보낼 수 없습니다.", "원본 보호를 위해 다른 경로를 지정하세요."
            )
        if not target.parent.is_dir() or target.is_dir():
            raise ValidationError(f"저장할 수 없는 경로입니다: {target}", "존재하는 폴더의 파일명을 지정하세요.")
        count = 0
        encoding = "utf-8-sig" if excel else "utf-8"
        with atomic_write(target, encoding=encoding, newline="") as file:
            writer = csv.writer(file)
            writer.writerow(CSV_COLUMNS)
            for tx in self.transactions.filtered(criteria):
                writer.writerow(
                    [tx.date, tx.type, tx.category, tx.amount, tx.memo, ",".join(tx.tags)]
                )
                count += 1
        return count


class BackupService:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def create(self, out_dir: Path | None = None) -> Path:
        """저장 파일 전체를 타임스탬프가 붙은 zip 하나로 묶는다."""
        folder = out_dir or self.storage.data_dir / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"backup_{datetime.now():%Y%m%d_%H%M%S_%f}.zip"
        try:
            with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as archive:
                for name in Storage.DATA_FILES:
                    path = self.storage.data_dir / name
                    if path.exists():
                        archive.write(path, name)
        except OSError:
            target.unlink(missing_ok=True)
            raise DataFileError("백업에 실패했습니다.", "디스크 공간과 폴더 권한을 확인하세요.") from None
        return target
