"""저장소 계층: JSONL 파일 읽기/쓰기만 담당한다.

- 읽기: 제너레이터로 한 줄씩 (파일 전체를 메모리에 올리지 않는다)
- 다시 쓰기: 임시 파일에 쓴 뒤 os.replace 로 원자적 교체
"""
import json
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Generic, Protocol, TypeVar

from .errors import AppError, DataFileError
from .models import Budget, Category, RecurringRule, Transaction


class Record(Protocol):
    def to_dict(self) -> dict[str, Any]: ...


T = TypeVar("T", bound=Record)


@contextmanager
def atomic_write(path: Path, encoding: str = "utf-8", newline: str = "\n") -> Iterator[IO[str]]:
    """성공하면 path 를 새 내용으로 교체하고, 실패하면 원본을 그대로 둔다."""
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding=encoding, newline=newline) as file:
            yield file
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class JsonlRepository(Generic[T]):
    """한 줄에 객체 하나를 저장하는 JSONL 저장소."""

    def __init__(self, path: Path, factory: Callable[[dict[str, Any]], T]) -> None:
        self.path = path
        self._factory = factory

    def ensure_file(self) -> bool:
        """파일이 없으면 만들고 True 를 돌려준다."""
        if self.path.exists():
            return False
        self.path.touch()
        return True

    def stream(self) -> Iterator[T]:
        """저장된 객체를 한 건씩 yield 한다."""
        if not self.path.exists():
            return
        number = 0
        try:
            with self.path.open("r", encoding="utf-8") as file:
                for number, line in enumerate(file, start=1):
                    if line.strip():
                        yield self._factory(json.loads(line))
        except (ValueError, KeyError, TypeError, AttributeError, AppError):
            raise DataFileError(
                f"저장 파일이 손상되었습니다: {self.path} ({number}번째 줄 근처)",
                "해당 줄을 고치거나 backups 폴더의 백업으로 복구하세요.",
            ) from None

    @staticmethod
    def _line(item: T) -> str:
        return json.dumps(item.to_dict(), ensure_ascii=False) + "\n"

    def append(self, item: T) -> None:
        # 손으로 편집해 마지막 줄바꿈이 없으면 두 건이 한 줄로 붙는 것을 막는다
        needs_newline = False
        if self.path.exists() and self.path.stat().st_size > 0:
            with self.path.open("rb") as file:
                file.seek(-1, os.SEEK_END)
                needs_newline = file.read(1) != b"\n"
        with self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(("\n" if needs_newline else "") + self._line(item))
            file.flush()
            os.fsync(file.fileno())

    def rewrite(self, items: Iterable[T]) -> None:
        """items 를 한 건씩 임시 파일에 쓴 뒤 원본과 교체한다."""
        with atomic_write(self.path) as file:
            for item in items:
                file.write(self._line(item))


class Storage:
    """데이터 폴더 안의 모든 저장 파일을 묶어 관리한다."""

    DATA_FILES: tuple[str, ...] = (
        "transactions.jsonl",
        "categories.jsonl",
        "budgets.jsonl",
        "recurring.jsonl",
        "meta.json",
    )

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.transactions = JsonlRepository(data_dir / "transactions.jsonl", Transaction.from_dict)
        self.categories = JsonlRepository(data_dir / "categories.jsonl", Category.from_dict)
        self.budgets = JsonlRepository(data_dir / "budgets.jsonl", Budget.from_dict)
        self.recurring = JsonlRepository(data_dir / "recurring.jsonl", RecurringRule.from_dict)
        self.meta_path = data_dir / "meta.json"

    def initialize(self) -> list[str]:
        """없는 저장 파일을 만들고, 새로 만든 파일 이름을 돌려준다."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        repositories = (self.transactions, self.categories, self.budgets, self.recurring)
        return [repo.path.name for repo in repositories if repo.ensure_file()]

    def load_counter(self, key: str) -> int:
        """지금까지 발급한 가장 큰 번호 (삭제한 id 를 재사용하지 않기 위함)."""
        if not self.meta_path.exists():
            return 0
        try:
            return int(json.loads(self.meta_path.read_text(encoding="utf-8")).get(key, 0))
        except (ValueError, TypeError, AttributeError):
            raise DataFileError(
                f"저장 파일이 손상되었습니다: {self.meta_path}",
                "이 파일을 삭제하면 저장된 내역을 기준으로 다시 만듭니다.",
            ) from None

    def save_counter(self, key: str, value: int) -> None:
        current: dict[str, int] = {
            name: self.load_counter(name) for name in ("last_tx", "last_rule")
        }
        current[key] = value
        with atomic_write(self.meta_path) as file:
            json.dump(current, file)
