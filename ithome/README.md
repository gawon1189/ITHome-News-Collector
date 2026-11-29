# ITHome 자동차 뉴스 — 로컬 사용법

IT之家 자동차 뉴스를 수집하고, 본문을 읽어 분류한 뒤 한국어 제목·중국어 원제·링크를 TXT와 Excel로 저장합니다. 별도 본문 요약문은 만들지 않습니다.

**모든 예시는 저장소의 `ithome/` 폴더에서 실행합니다.** `/path/to/ITHome-News-Collector`는 실제로 내려받은 저장소 경로로 바꾸세요. Python 3.11 이상과 로그인된 Codex CLI가 필요합니다. DeepSeek 버전(`process_news_ds.py`)은 폐기되어 사용하지 않습니다.

```bash
cd /path/to/ITHome-News-Collector/ithome
python -m pip install -r miscellaneous/requirements/requirements.txt
codex --version
codex login status
# 로그인이 필요한 경우
codex login
```

기본 모델은 `gpt-6.2-sol`, 추론 수준은 `xhigh`입니다. 다른 설정은 `--model`과 `--effort`로 지정합니다. CLI 연결 문제는 [연결 확인 안내](miscellaneous/CODEX_CLI_GUIDE.md)를 참고하세요.

## 1. 가장 자주 쓰는 흐름

### 하루치 수집

```bash
python crawler.py --date 2026-11-22
```

완료 화면의 `output` 경로를 확인합니다. 예: `runs/20261123_010039_482399`.

### 분류·번역

아래 `<수집폴더>`를 실제 폴더 이름으로 바꿉니다. 꺾쇠를 그대로 입력하지 마세요.

```bash
# 모델 호출 전에 처리할 기사 수와 예정 호출 수 확인
python process_news.py runs/<수집폴더> --dry-run

# 전체 처리
python process_news.py runs/<수집폴더>
```

완료 화면의 `output` 아래에서 **`news.txt`**를 열면 됩니다. `classified.xlsx`에는 제외 기사와 분류 사유도 들어 있습니다.

| 파일 | 용도 |
|---|---|
| `news.txt` | 복사·공유할 한국어 제목, 중국어 원제, 링크 |
| `classified.xlsx` | 분류·번역·제외 사유·전체 본문 검토 |
| `classified.jsonl` | 재개·재출력에 사용하는 처리 결과 |
| `manifest.json` | 처리 건수, 설정, 수집 상태 |
| `errors.json`, `logs/` | 실패 원인 확인 |
| `prompt_used.md`, `schema_used.json`, `template_used.json`, `brands_used.json` | 실행 당시 지침·양식·브랜드 사전 |

파일명에 `.sample`이 있으면 일부 기사만 선택한 결과, `.partial`이 있으면 처리 미완료 결과입니다. **일반 `news.txt`라도 수집 누락 여부는 별도로 확인해야 합니다.** `manifest.json`의 `source_manifest.traversal_complete`는 수집 완료 여부, `interval_closed`는 해당 기간이 끝났는지를 나타냅니다.

## 2. 수집 기간 바꾸기

```bash
# 중국 시간 기준 전날
python crawler.py

# 양 끝 날짜 포함
python crawler.py --start 2026-11-21 --end 2026-11-22

# 09시 이상, 18시 미만
python crawler.py --start '2026-11-22T09:00:00' --end '2026-11-22T18:00:00'

# 이미지 파일도 다운로드
python crawler.py --date 2026-11-22 --download-images
```

시간대는 `Asia/Shanghai (UTC+8)`입니다. 당일 수집은 실행 시점까지의 중간 집계입니다. 수집 폴더에는 `articles.jsonl`, `articles.xlsx`, 원본 `html/`, 수집 상태·오류 파일이 저장됩니다. 다음 단계 입력은 `articles.jsonl` 또는 수집 폴더를 권장합니다.


### 접근할 수 없는 기사 링크

기사 본문 요청이 HTTP **404(Not Found)·410(Gone)**을 반환하면 해당 기사만 건너뛰고 나머지를 수집합니다. 이 경우 같은 링크를 즉시 재시도하지 않으며, 다른 오류가 없으면 수집은 성공으로 종료합니다.

- 건너뛴 URL·기사 ID·HTTP 상태는 수집 폴더의 `skipped_articles.json`, `manifest.json`의 `skipped_articles`·`skipped_count`, `articles.xlsx`의 `Skipped` 시트에서 확인합니다.
- 건너뛴 기사는 번역 입력에 넣지 않습니다. 타임아웃·403·429·5xx·본문 파싱 실패·목록 수집 오류는 계속 실제 오류로 처리합니다.
- 모든 링크가 404·410이면 수집은 0건으로 끝납니다. 로컬 번역기는 빈 입력을 처리하지 않으므로 기록을 확인하세요.

## 3. 새 기사 갱신 / 실패 재개

| 하고 싶은 일 | 사용할 옵션 |
|---|---|
| 같은 기간을 다시 수집해 새 기사·수정 기사만 처리 | `--update-from` |
| 동일한 수집 원문에서 실패한 기사만 다시 처리 | `--resume-from` |
| 모델 호출 없이 저장된 결과를 다시 출력 | `--resume-from` + `--offline` |
| 성공 캐시도 무시하고 전부 다시 판단 | `--refresh` |

```bash
# 재수집한 목록과 이전 결과를 비교
python process_news.py runs/<새수집폴더> --update-from processed/<이전결과> --dry-run

# 신규·수정 기사만 처리하고 전체 뉴스 다시 만들기
python process_news.py runs/<새수집폴더> --update-from processed/<이전결과>

# 실패한 실행 이어서 처리
python process_news.py runs/<수집폴더> --resume-from processed/<부분완료결과>
```

- `--update-from`은 새 목록에 없는 이전 기사도 보존합니다. 같은 기간의 결과를 선택하세요. 다른 날짜와의 혼합을 자동 차단하지 않습니다.
- `--resume-from`은 이전 원문이 바뀌거나 빠졌으면 중단합니다.
- 모델·추론 수준·프롬프트·사전·스키마가 달라진 상태에서 이전 판단을 그대로 이어 쓰지 않습니다. 변경된 기준으로 다시 판단하려면 두 재개 옵션 없이 처리하세요.
- 이전 모델 설정으로 재개하려면 해당 결과의 `manifest.json`을 보고 `--model`·`--effort`를 맞춥니다.
- `--refresh`와 재개 옵션은 함께 쓰지 않습니다. `--update-from`과 `--limit`도 함께 쓰지 않습니다.
- 결과는 항상 새 폴더에 저장합니다. 기존 결과를 덮어쓰지 않습니다.

## 4. 브랜드 사전 관리

**`config/brands.json`만 편집하면 됩니다.** 프롬프트 속 긴 브랜드 목록은 이 파일로 분리했습니다.

```json
[
  {"preferred": "BYD", "aliases": ["比亚迪", "비야디"]},
  {"preferred": "창청", "aliases": ["长城", "GWM", "창청자동차"]},
  {"preferred": "훙멍즈싱", "aliases": ["鸿蒙智行", "홍멍즈싱"]}
]
```

위는 일부 항목 예시입니다. 기존 파일의 다른 항목은 유지하고 추가·수정하세요.

- `preferred`: 최종 한국어 제목에 사용할 표기.
- `aliases`: 같은 브랜드를 가리키는 중국어·영문·한국어 변형.
- **표기를 바꿀 때는 이전 `preferred`도 `aliases`에 넣으세요.** 예: `BYD`를 `비야디`로 바꾸면 별칭에 `BYD`를 추가합니다.
- 같은 별칭을 서로 다른 브랜드에 중복 지정하면 실행 전에 오류로 알려줍니다.
- 사전은 모델 지침으로 전달되고, 출력 때 등록된 별칭을 한 번 더 정리합니다. 중국어 원제·본문은 바꾸지 않습니다.
- 사전에 없는 표현이나 문맥상 잘못 번역한 브랜드까지 자동으로 교정하는 기능은 아닙니다.

다른 사전을 일시적으로 쓰려면 `--brands config/my_brands.json`을 지정합니다.

### 클라우드와 같은 사전 쓰기

로컬 사전을 기준으로 관리하고 다음 명령으로 저장소 루트의 `config/brands.json`에 복사합니다. 기존 작업 폴더처럼 상위에 `ithome-cloud/`가 있으면 그 폴더를 대상으로 사용합니다.

```bash
python sync_brands.py
python sync_brands.py --check
```

클라우드 실행 환경까지 반영하려면 클라우드 이미지를 다시 빌드·배포해야 합니다. 동기화는 `config/brands.json`만 복사합니다.

### 기존 결과의 브랜드 표기만 바꾸기

```bash
python process_news.py runs/<수집폴더> \
  --resume-from processed/<이전결과> --offline
```

이 명령은 저장된 분류·번역을 사용하고 현재 사전과 TXT 양식을 적용합니다. Codex 로그인·모델 호출이 필요 없습니다. 기존 모델·추론 설정과 지침은 저장된 결과에서 읽습니다. **분류 기준을 새로 적용하거나 누락된 기사를 번역하지는 않습니다.** 부분 완료 결과는 그대로 부분 완료 상태입니다.

사전 분리 이전 결과도 이 방식으로 재출력할 수 있습니다. 새 번역을 수행하는 경우 사전이 지침에 추가되므로 기존 캐시와 구분되며, 최초 한 번 재처리가 발생할 수 있습니다.

## 5. 분류 기준과 TXT 양식 바꾸기

| 변경할 내용 | 편집할 파일 | 모델 호출 |
|---|---|---|
| 포함·제외, 분류·번역 원칙 | `prompts/classify_translate.md` | 새 판단 필요 |
| 브랜드 지정 표기 | `config/brands.json` | 기존 결과의 별칭 정리만 하면 불필요 |
| 제목·원제·링크 배치 | `templates/news_format.json` | 불필요 |

분류는 **신차 출시 → 출시 예정 → 업계 동향** 순서입니다. 오토바이·드론·항공기 등 비자동차 주제는 제외하며, 제외 결과는 Excel과 JSONL에 보존합니다. 각 범주 안에서는 발행 시간순으로 정렬합니다.

현재 TXT 기본 양식은 다음과 같습니다.

```text
(신차 출시)

. 한국어 제목
중국어 원제
https://기사주소
```

`templates/news_format.json`의 `item`에 사용할 수 있는 값:
`{number}`, `{category}`, `{title_ko}`, `{title_zh}`, `{url}`, `{published_at}`.

예를 들어 번호를 붙이려면:

```json
"item": "{number}. {title_ko}\n{title_zh}\n{url}"
```

양식 수정 후에는 4절의 `--offline` 명령으로 다시 출력하세요. 범주명이나 응답 필드 자체를 바꾸는 작업은 스키마와 Python 코드도 함께 변경해야 합니다.

## 6. 자주 쓰는 옵션과 문제 해결

```bash
# 처음 1건만 연결 점검: 실제 모델 호출 발생
python process_news.py runs/<수집폴더> --limit 1

# 배치당 제한 시간을 늘리기
python process_news.py runs/<수집폴더> --timeout 600

# TXT·JSONL만 출력
python process_news.py runs/<수집폴더> --no-xlsx
```

기본 배치는 최대 4건·기사 JSON 24,000자, 요청 제한 시간은 300초입니다. `--batch-size`·`--max-batch-chars`로 조절하며, 긴 단일 기사의 본문은 자르지 않습니다.

| 증상 | 확인·해결 |
|---|---|
| 파일을 찾지 못함 | 먼저 `cd /path/to/ITHome-News-Collector/ithome` 실행 |
| Codex를 찾지 못함 | `command -v codex` 확인 또는 `--codex /실제/경로/codex` 지정 |
| 지침·모델 불일치로 재개 실패 | 기존 설정으로 맞추거나 재개 옵션 없이 새 기준으로 처리. 표기·양식만 바꾸면 `--offline` |
| 일부 배치 실패 | `errors.json`과 `logs/` 확인 후 같은 입력으로 재실행 |
| 사용 한도 오류 | 한도 회복 후 재실행 |
| 수집 결과 0건 | 기간과 수집 오류 확인. 현재 번역기는 빈 입력을 오류로 종료 |
| 수집 도중 오류 | 수집 `manifest.json`과 `errors.json` 확인 후 같은 기간 재수집 |

### 폴더 이동 전 캐시

이전 작업 폴더의 `.news_cache/`는 GitHub에 포함하지 않습니다. 현재 기본 캐시는 `ithome/.news_cache/`입니다. 이전 캐시를 계속 쓰려면 `--cache /기존/작업폴더/.news_cache`를 붙이세요. 지침·사전·모델·CLI 버전 등이 일치해야 재사용됩니다. 폐기한 DeepSeek 캐시는 사용하지 않습니다.

수집기의 기본 `runs/`는 **현재 작업 폴더** 기준입니다. 번역기의 기본 `processed/`, `.news_cache/`와 설정 파일은 **프로그램 폴더** 기준입니다. 명시적으로 지정한 상대 경로는 현재 작업 폴더 기준입니다.

종료 코드: `0` 선택한 기사 처리 완료 또는 dry-run 성공, `2` 오류·미완료, `130` 사용자 중단. 수집기는 오류·부분 수집 시 `2`를 반환합니다.

## 7. 테스트

```bash
python -m unittest discover -s miscellaneous -v
```

외부 모델을 호출하지 않습니다. 수집·배치·캐시·증분 갱신·오프라인 출력·브랜드 사전을 확인합니다. 저장된 과거 결과와 `work/` 안의 백업은 당시 기록이며, 현재 사용법은 이 문서를 기준으로 합니다.
