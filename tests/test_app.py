"""실행: python -m unittest -v"""
import csv
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from budget_app.cli import main


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data"

    def run_app(self, *args: str, inputs: list[str] | None = None) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), \
                patch("builtins.input", side_effect=inputs or [EOFError()]):
            try:
                code = main(["--data-dir", str(self.data), *args])
            except SystemExit as error:
                code = int(error.code or 0)
        text = output.getvalue()
        self.assertNotIn("Traceback", text)
        return code, text

    def add(self, day: str = "2024-01-15", kind: str = "expense", category: str = "식비",
            amount: str = "15000", memo: str = "점심", tags: str = "meal") -> str:
        code, text = self.run_app("add", inputs=[day, kind, category, amount, memo, tags])
        self.assertEqual(code, 0, text)
        return text.split("거래 번호 ")[1].split()[0]

    def rows(self, name: str = "transactions") -> list[dict]:
        path = self.data / f"{name}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_initialize_creates_files_and_categories(self) -> None:
        code, text = self.run_app("category", "list")
        self.assertEqual(code, 0)
        self.assertIn("1. 식비", text)
        for name in ("transactions", "categories", "budgets"):
            self.assertTrue((self.data / f"{name}.jsonl").exists())

    def test_add_reasks_invalid_input_and_registers_category(self) -> None:
        inputs = ["2024-13-40", "2024-01-15", "spend", "expense", "food", "y",
                  "-5", "0", "1.5", "15,000", "", ""]
        code, text = self.run_app("add", inputs=inputs)
        self.assertEqual(code, 0, text)
        self.assertIn("날짜 형식", text)
        self.assertEqual(self.rows()[0]["amount"], 15000)
        self.assertEqual(self.rows()[0]["category"], "food")

    def test_list_is_latest_first_and_limited(self) -> None:
        for day in ("2024-01-10", "2024-01-20", "2024-01-15"):
            self.add(day=day)
        _, text = self.run_app("list", "-limit", "2")
        self.assertLess(text.index("2024-01-20"), text.index("2024-01-15"))
        self.assertNotIn("2024-01-10", text)

    def test_list_shows_total_balance_of_all_records(self) -> None:
        self.add(day="2024-01-01", kind="income", category="용돈", amount="50000")
        self.add(day="2024-01-02", amount="8000")
        _, text = self.run_app("list", "--limit", "1")
        self.assertIn("총 잔액  : 42,000원", text)

    def test_search_conditions(self) -> None:
        self.add(memo="학식 점심", tags="school")
        self.add(day="2024-02-01", category="교통", memo="버스", tags="")
        _, text = self.run_app("search", "--from", "2024-01-01", "-to", "2024-01-31",
                               "--category", "식비", "--type", "expense", "-q", "점심",
                               "--tag", "school")
        self.assertIn("TX-000001", text)
        self.assertNotIn("TX-000002", text)

    def test_update_delete_and_missing_id(self) -> None:
        tx_id = self.add()
        self.assertEqual(self.run_app("update", "--id", tx_id, "--amount", "999", "--memo", "")[0], 0)
        self.assertEqual((self.rows()[0]["amount"], self.rows()[0]["memo"]), (999, ""))
        self.assertEqual(self.run_app("delete", "--id", tx_id)[0], 0)
        for command in (("delete", "--id", tx_id), ("update", "--id", tx_id, "--amount", "1")):
            code, text = self.run_app(*command)
            self.assertEqual(code, 1)
            self.assertIn("없는 데이터", text)
        self.assertEqual(self.add(), "TX-000002")  # 삭제한 id 는 재사용하지 않는다

    def test_summary_and_budget(self) -> None:
        self.add(kind="income", category="용돈", amount="1000")
        self.add(amount="600")
        self.assertEqual(self.run_app("budget", "set", "--month", "2024-01", "--amount", "500")[0], 0)
        _, text = self.run_app("summary", "--month", "2024-01", "--top", "1")
        for expected in ("총 수입", "1,000원", "600원", "400원", "120.0%", "[경고]", "1위  식비"):
            self.assertIn(expected, text)
        self.assertIn("데이터 없음", self.run_app("summary", "--month", "2030-01")[1])

    def test_category_remove_in_use(self) -> None:
        self.add()
        code, text = self.run_app("category", "remove", "식비")
        self.assertEqual(code, 1)
        self.assertIn("사용 중", text)
        self.assertEqual(self.run_app("category", "remove", "식비", "--replace", "기타")[0], 0)
        self.assertEqual(self.rows()[0]["category"], "기타")

    def test_import_export_round_trip(self) -> None:
        source = self.root / "in.csv"
        source.write_text(
            "date,type,category,amount,memo,tags\n"
            '2024-01-01,expense,식비,100,"a,b","x,y"\n'
            "2024-01-02,expense,없음,100,,\n"
            "bad,expense,식비,100,,\n", encoding="utf-8-sig")
        code, text = self.run_app("import", "--from", str(source))
        self.assertEqual(code, 0, text)
        self.assertIn("가져옴 1건, 건너뜀 2건", text)
        out = self.root / "out.csv"
        self.assertEqual(self.run_app("export", "--out", str(out), "--month", "2024-01")[0], 0)
        with out.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual((rows[0]["memo"], rows[0]["tags"]), ("a,b", "x,y"))
        self.assertEqual(self.run_app("export", "--out", str(out))[0], 1)
        target = self.data / "transactions.jsonl"
        self.assertEqual(self.run_app("export", "--out", str(target), "--month", "2024-01")[0], 1)
        self.assertEqual(len(self.rows()), 1)

    def test_non_utf8_import_changes_nothing(self) -> None:
        self.add()
        source = self.root / "cp949.csv"
        source.write_bytes("date,type,category,amount\n2024-01-01,expense,식비,1\n".encode("cp949"))
        self.assertEqual(self.run_app("import", "--from", str(source))[0], 1)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(list(self.data.glob("*.tmp")), [])

    def test_failed_replace_keeps_original(self) -> None:
        tx_id = self.add()
        with patch("budget_app.storage.os.replace", side_effect=OSError(28, "disk full")):
            self.assertEqual(self.run_app("delete", "--id", tx_id)[0], 1)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(list(self.data.glob(".*.tmp")), [])

    def test_recurring_apply_once_and_month_end(self) -> None:
        inputs = ["expense", "월세", "400000", "31", "2024-01", "월세", ""]
        self.assertEqual(self.run_app("recurring", "add", inputs=inputs)[0], 0)
        self.assertIn("새로 만듦 1건", self.run_app("recurring", "apply", "--month", "2024-02")[1])
        self.assertIn("새로 만듦 0건, 이미 있음 1건", self.run_app("recurring", "apply", "--month", "2024-02")[1])
        self.assertEqual(self.rows()[0]["date"], "2024-02-29")
        self.assertIn("새로 만듦 0건", self.run_app("recurring", "apply", "--month", "2023-12")[1])

    def test_backup(self) -> None:
        self.add()
        self.assertEqual(self.run_app("backup")[0], 0)
        archive = next((self.data / "backups").glob("backup_*.zip"))
        with zipfile.ZipFile(archive) as zipped:
            self.assertIn("transactions.jsonl", zipped.namelist())

    def test_menu_by_number_and_name(self) -> None:
        code, text = self.run_app(inputs=[
            "1", "", "2", "1", "8000", "점심", "", "",
            "거래 추가", "", "수입", "용돈", "50000", "", "", "",
            "2", "", "",
            "0",
        ])
        self.assertEqual(code, 0, text)
        self.assertIn("MY POCKET", text)
        self.assertEqual([(r["type"], r["category"]) for r in self.rows()],
                         [("expense", "식비"), ("income", "용돈")])
        for english in ("expense", "income"):
            self.assertNotIn(english, text)

    def test_menu_edit_cancel_delete_and_recover_from_error(self) -> None:
        self.add()
        code, text = self.run_app(inputs=[
            "3", "1", "", "", "교통", "9000", "-", "", "",
            "1", "취소", "",
            "99", "",
            "4", "1", "예", "",
            "0",
        ])
        self.assertEqual(code, 0, text)
        self.assertIn("취소했습니다", text)
        self.assertIn("없는 메뉴", text)
        self.assertEqual(self.rows(), [])

    def test_category_number_in_options(self) -> None:
        self.add(category="3")
        self.assertEqual(self.rows()[0]["category"], "교통")
        self.assertIn("TX-000001", self.run_app("search", "--category", "3")[1])
        self.assertEqual(self.run_app("update", "--id", "1", "--category", "99")[0], 1)
        self.assertEqual(self.run_app("delete", "--id", "1")[0], 0)

    def test_errors_and_help(self) -> None:
        for command in (["add"], ["list", "--limit", "0"], ["summary", "--month", "2024-13"]):
            code, text = self.run_app(*command)
            self.assertNotEqual(code, 0)
            self.assertIn("[오류]", text)
        for command in (["-help"], ["list", "-help"], ["budget", "set", "-help"]):
            self.assertEqual(self.run_app(*command)[0], 0)
        (self.data / "transactions.jsonl").write_text("{broken\n", encoding="utf-8")
        code, text = self.run_app("list")
        self.assertEqual(code, 1)
        self.assertIn("손상", text)


if __name__ == "__main__":
    unittest.main()
