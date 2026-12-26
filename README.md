# 대학생용 용돈 기입장 (budget_app)

Python 3.10 이상, 표준 라이브러리만 사용합니다. 설치할 것은 없습니다.

## 실행 방법

`budget_app` 폴더가 보이는 위치(이 README가 있는 폴더)에서 실행합니다.

```bash
python -m budget_app          # 메뉴 화면
python -m budget_app -help
python -m budget_app add
python -m budget_app <command> -help
```

메뉴에서는 번호나 메뉴 이름으로 고르고, 입력 도중 `취소`(또는 `q`)를 입력하면 그만둡니다.
거래 내역 아래의 총 잔액은 화면에 보이는 건수와 관계없이 전체 거래 기준입니다.
카테고리는 번호와 이름 모두, 거래 번호는 `TX-000003`과 `3` 모두 입력할 수 있습니다.
화면에는 수입/지출로 표시하고, 저장 파일과 CSV에는 `income`/`expense`로 저장합니다.

Windows에서는 `python` 대신 `py`, macOS/Linux에서는 `python3`를 써야 할 수 있습니다.

옵션은 `--limit`(리눅스 긴 옵션)과 `-limit` 두 표기를 모두 받습니다.

## 주요 명령 예시

```bash
python -m budget_app add                                   # 대화형 입력 (날짜에서 엔터=오늘)
python -m budget_app list --limit 10
python -m budget_app search --from 2024-01-01 --to 2024-01-31 --category 식비 --type expense
python -m budget_app search -q 점심 --tag meal
python -m budget_app summary --month 2024-01 --top 3
python -m budget_app budget set --month 2024-01 --amount 500000
python -m budget_app budget show
python -m budget_app category add 간식                      # 이름 생략 시 대화형
python -m budget_app category list
python -m budget_app category remove 간식 --replace 식비      # 사용 중이면 --replace 필수
python -m budget_app update --id TX-000001 --amount 12000 --memo "저녁"
python -m budget_app delete --id TX-000001
python -m budget_app import --from sample_import.csv
python -m budget_app export --out export.csv --month 2024-01
python -m budget_app export --out export.csv --from 2024-01-01 --to 2024-03-31 --excel
python -m budget_app backup
python -m budget_app recurring add                          # 월급/월세 규칙 등록
python -m budget_app recurring list
python -m budget_app recurring apply --month 2024-02        # 그 달의 거래 생성
python -m budget_app recurring remove --id RC-001
python -m budget_app --data-dir ./mydata list               # 저장 폴더 변경
```

**`update` 명령은 옵션 방식(안 A)으로 고정**합니다. 지정한 항목만 바뀝니다.
메뉴의 '거래 수정'은 같은 수정 기능을 질문 형태로 감싼 편의 화면입니다.

## 저장 파일 위치와 형식

기본 위치는 실행한 폴더의 `./data` 이며 `--data-dir`로 바꿀 수 있습니다.
형식은 UTF-8 JSONL(한 줄에 객체 하나)입니다. 파일이 없으면 자동 생성합니다.

| 파일 | 내용 | 예 |
| --- | --- | --- |
| transactions.jsonl | 거래 | `{"id":"TX-000001","type":"expense","date":"2024-01-15","amount":15000,"category":"식비","memo":"점심","tags":["meal"],"recurring_key":""}` |
| categories.jsonl | 카테고리 | `{"name":"식비"}` |
| budgets.jsonl | 월 예산 | `{"month":"2024-01","amount":500000}` |
| recurring.jsonl | 반복 규칙 | `{"id":"RC-001","type":"expense","day":25,...}` |
| meta.json | 마지막 발급 번호 | `{"last_tx":1,"last_rule":0}` |
| app.log | 실행 로그, 실행 시간 | |
| backups/ | 백업 zip | |

카테고리 파일이 비어 있으면 기본 카테고리를 자동 생성합니다(안 A):
식비, 카페, 교통, 월세, 통신, 교재, 문화, 쇼핑, 용돈, 알바, 장학금, 기타

## import / export CSV 스키마

UTF-8, 헤더 포함.

| column | required | 설명 |
| --- | --- | --- |
| date | Y | YYYY-MM-DD |
| type | Y | income / expense |
| category | Y | 등록된 카테고리 |
| amount | Y | 양수 정수 |
| memo | N | 문자열 |
| tags | N | 쉼표(,) 구분 문자열 |

- 잘못된 행은 줄 번호와 이유를 출력하고 건너뜁니다(최대 10건 표시).
- 없는 카테고리까지 등록하려면 `--add-categories`를 붙입니다.
- 같은 파일을 두 번 가져오면 거래가 중복 등록됩니다.
- `export --month`와 `--from/--to`를 함께 쓰면 모두 만족하는 거래만 저장합니다.
- `--excel`은 엑셀에서 한글이 깨지지 않도록 UTF-8 BOM을 붙입니다.

## 구조

| 모듈 | 책임 |
| --- | --- |
| cli.py | 명령 해석, 결과 출력 |
| menu.py | 첫 화면 메뉴 |
| ui.py | 화면 입력 도우미 |
| services.py | 업무 규칙(검증 연계, 요약, 반복, CSV, 백업) |
| storage.py | JSONL 읽기(제너레이터)/쓰기(원자적 교체) |
| models.py | dataclass 데이터 구조 |
| validators.py | 입력 검증 |
| formatters.py | 표 정렬 |
| decorators.py | 예외 처리, 실행 로그, 시간 측정 |
| errors.py | 사용자 정의 예외 |

## 설계 결정과 한계

- **스트리밍**: 파일은 한 줄씩 읽습니다. `list`는 `heapq.nlargest`로 N건만 메모리에 둡니다.
  `search`를 `--limit` 없이 실행하면 최신순 정렬을 위해 *조건에 맞는 결과*는 모두 메모리에 모읍니다.
- **안전성**: 수정/삭제/가져오기는 임시 파일에 쓴 뒤 `os.replace`로 교체합니다.
  `add`는 파일 끝에 한 줄을 덧붙입니다.
- 두 터미널에서 동시에 저장하는 상황(파일 잠금)은 지원하지 않습니다.
- 반복 내역은 `apply`를 실행해야 생성되며, 같은 규칙은 한 달에 한 번만 생성됩니다.
  생성된 거래를 삭제한 뒤 다시 `apply`하면 다시 생깁니다. CSV로 옮기면 이 연결 정보는 빠집니다.

## 백업 복구

`backups/backup_날짜_시간.zip`의 압축을 데이터 폴더에 풀어 덮어씁니다.
복구 전에 현재 상태를 `backup`으로 한 번 더 저장해 두세요.

## 테스트

```bash
python -m unittest -v
```
