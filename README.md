# ITHome 자동차 뉴스 — 자동 메일 사용법

중국 시간 기준 전날 뉴스를 수집·분류·제목 번역하고, 결과를 Google Cloud Storage(GCS)에 저장한 뒤 이메일로 보냅니다. 저장소 루트는 Cloud Run Job의 빌드 소스이며, 로컬판은 `ithome/`에 있습니다.

- [로컬판 사용법](ithome/README.md)
- 클라우드판 사용법은 아래 내용을 따릅니다.
- Docker 빌드 위치는 저장소 루트입니다. `ithome/`은 컨테이너에 포함하지 않습니다.

**일상 실행은 인수 없이, 수정본은 생성 → 미리보기 → 지정 발송 순서로 사용합니다.**

## 1. 실행 방법 고르기

Cloud Run Job의 명령은 Dockerfile의 ENTRYPOINT를 유지하고 **인수**만 바꿉니다. 로컬에서 실행할 때는 아래 예시처럼 `python job.py`를 앞에 붙입니다. 로컬 실행도 GCS 자격 증명과 모드별 환경변수가 필요합니다.

| 목적 | 인수 | 수집·모델 호출 | 메일 발송 |
|---|---|---|---|
| 매일 전날 뉴스 보내기 | 없음 | 완성 보고서가 없을 때 | 있음 |
| 특정 날짜 처리 | `--date 2026-11-22` | 완성 보고서가 없을 때 | 있음 |
| 저장된 일간 보고서 보내기 | `--mode resend --date …` | 없음 | 미발송 수신자만 |
| 같은 보고서 의도적으로 다시 보내기 | 위 인수 + `--resend-id fix-1` | 없음 | 있음 |
| 최신 원문·지침으로 새 버전 만들기 | `--mode rebuild --date …` | 재수집, 유효 캐시 재사용 | 없음 |
| 번역도 전부 다시 하기 | 위 인수 + `--refresh` | 전체 재처리 | 없음 |
| 양식·브랜드 표기만 새로 적용 | `--mode render --date …` | 없음 | 없음 |
| 저장 결과를 로컬에 내려받아 보기 | `--mode preview --date … --output previews` | 없음 | 없음 |

기본 날짜는 `Asia/Shanghai` 기준 전날입니다. `daily` 이외의 모드는 `--date`가 필수이며, 오늘·미래 날짜는 처리하지 않습니다.

## 2. 수정본 만들고 보내기

### A. 분류·번역 기준이나 원문을 새로 적용

프롬프트·사전·코드 변경을 이미지에 반영한 뒤 실행합니다.

```bash
python job.py --mode rebuild --date 2026-11-22
```

재수집 후 현재 지침으로 처리합니다. 원문·지침·사전·모델 설정이 같은 기사는 캐시를 재사용합니다. 같은 조건에서도 전부 다시 번역하려면 `--refresh`를 추가하세요. 실제 모델 호출 비용이 발생할 수 있습니다.

### B. TXT 양식·메일 양식·등록된 브랜드 표기만 수정

```bash
python job.py --mode render --date 2026-11-22
```

저장된 `classified.jsonl`을 사용합니다. **크롤링과 모델 호출 없이** 현재 브랜드 사전·TXT 양식·메일 화면을 적용해 새 버전을 만듭니다. 기사 분류나 번역 내용을 새로 판단하지는 않습니다.

이전 프로그램이 만든 완성 보고서도 필요한 JSONL·설정·manifest 파일이 남아 있으면 재출력할 수 있습니다.

### C. 생성된 버전 확인

`rebuild`와 `render`가 성공하면 다음 정보가 출력됩니다.

```json
{
  "report_id": "32자리 버전 ID",
  "prefix": "results/2026-11-22/버전ID",
  "preview": "results/2026-11-22/버전ID/email.html",
  "sent": false
}
```

**새 버전은 원래 일간 보고서를 대체하지 않고 메일도 보내지 않습니다.** 기존 결과와 발송 기록은 유지됩니다. 아래 `<버전ID>`를 출력된 실제 32자리 ID로 바꾸세요.

GCS에서 해당 폴더의 `email.html`을 내려받아 브라우저로 열거나, GCS에 접근할 수 있는 로컬 환경에서:

```bash
python job.py --mode preview --date 2026-11-22 \
  --report-id <버전ID> --output previews
```

`previews/2026-11-22/<버전ID>/email.html`과 첨부파일을 확인합니다. `preview`를 Cloud Run에서 실행하면 파일은 컨테이너 임시 공간에만 저장되므로, 다운로드가 목적이면 GCS 또는 로컬 실행을 사용하세요.

다른 수정본을 기준으로 다시 출력할 수도 있습니다.

```bash
python job.py --mode render --date 2026-11-22 --report-id <이전버전ID>
```

### D. 확인한 수정본 발송

```bash
python job.py --mode resend --date 2026-11-22 \
  --report-id <확인한버전ID> --resend-id correction-1
```

- `MAIL_TO`에 지정한 수신자에게 보냅니다. 제목에는 **[수정본]**이 붙습니다.
- 같은 날짜·발송 ID·수신자로 재실행하면 이미 발송한 건은 건너뜁니다.
- 다른 보고서에 같은 발송 ID를 재사용하면 오류로 알려줍니다. 다음 수정본에는 `correction-2`처럼 새 ID를 쓰세요.
- `--report-id` 없이 실행하는 `daily`/`resend`는 계속 원래 일간 보고서를 사용합니다. 수정본 발송 시 버전 ID를 꼭 지정하세요.
- `--report-id`를 지정한 발송에는 `--resend-id`가 필수입니다.

## 3. 브랜드·분류·양식 수정

| 수정할 내용 | 파일 | 기존 결과 반영 |
|---|---|---|
| 브랜드 지정 표기 | `config/brands.json` | `render` 또는 `rebuild` |
| 분류·번역 기준 | `prompts/classify_translate.md` | `rebuild` |
| TXT 첨부 배치 | `templates/news_format.json` | `render` |
| HTML 메일 화면 | `mail_view.py` | `render` |

로컬판 `ithome/config/brands.json`을 기준 사전으로 관리하는 방법을 권장합니다.

```bash
cd /path/to/ITHome-News-Collector/ithome
python sync_brands.py
python sync_brands.py --check
```

사전 항목은 다음 형태입니다. 표기를 바꿀 때 이전 지정 표기도 별칭에 남겨야 저장된 제목에 적용할 수 있습니다.

```json
{"preferred": "BYD", "aliases": ["比亚迪", "비야디"]}
```

사전은 모델에 전달하고 최종 한국어 제목에도 적용합니다. 중국어 원제·본문은 유지합니다. 중복 별칭은 실행 전에 검사합니다. 자세한 편집법은 [로컬 사전 안내](ithome/README.md#4-브랜드-사전-관리)를 참고하세요.

**파일 수정·사전 동기화만으로 실행 중인 클라우드 이미지가 바뀌지는 않습니다.** 아래 배포 절차로 새 이미지를 반영하세요. API에는 별도 웹 검색 도구를 연결하지 않았습니다.

## 4. 받는 메일의 구성

- 상단: 날짜, 수집·포함·제외 건수, 분류별 건수.
- 본문: 분류별 한국어 제목 링크, 중국어 원제, 발행 시각. 모바일 폭에 맞춰 표시합니다.
- HTML을 표시하지 않는 메일 앱에서는 텍스트 본문을 제공합니다.
- 첨부: `ithome_2026-11-22_news.txt`, `ithome_2026-11-22_classified.xlsx`처럼 날짜가 포함됩니다.
- 정상 수집 0건과 전부 제외된 경우를 구분해 안내합니다.
- 이전 형식의 보고서는 재발송할 수 있습니다. 새 HTML 구성과 건수를 적용하려면 먼저 `render`하세요.

TXT 첨부의 양식과 HTML 메일 화면은 별도로 관리합니다. `templates/news_format.json`을 바꿔도 HTML 메일의 배치가 바뀌지는 않습니다.

## 5. 최초 배포와 설정

### 환경변수

Cloud Run Job → 설정 편집 → 컨테이너 → 변수 및 보안 비밀에서 설정합니다.

| 이름 | 필요 시점 | 값 / 기본값 |
|---|---|---|
| `GCS_BUCKET` | 모든 모드 | 버킷 이름만. `gs://` 제외 |
| `GCS_PREFIX` | 선택 | 버킷 안 공통 경로. 기본 빈 값 |
| `OPENAI_API_KEY` | 신규 보고서 생성·rebuild | OpenAI API 키, Secret 참조 |
| `OPENAI_MODEL` | 선택 | `gpt-6-astra` |
| `OPENAI_REASONING_EFFORT` | 선택 | `medium` |
| `OPENAI_TIMEOUT` | 선택 | API 읽기 제한 시간 `300`초 |
| `BATCH_SIZE` | 선택 | `4` |
| `SMTP_HOST` | daily·resend | SMTP 호스트 |
| `SMTP_PORT` | daily·resend | 제공업체 포트. 보통 SSL `465`, STARTTLS `587` |
| `SMTP_SECURITY` | 선택 | `ssl` 또는 `starttls`, 기본 `ssl` |
| `SMTP_USER` | daily·resend | SMTP 로그인 계정 |
| `SMTP_PASSWORD` | daily·resend | 비밀번호/앱 인증코드, Secret 참조 |
| `MAIL_FROM` | daily·resend | 발신 이메일 주소 |
| `MAIL_TO` | daily·resend | 수신 이메일 주소. 여러 명은 쉼표로 구분 |

`render`·`preview`에는 OpenAI 키와 SMTP 설정이 필요 없습니다. 이메일은 표시 이름 없이 주소만 입력합니다. 수신자마다 따로 발송하며 SMTP OAuth 인증은 구현하지 않았습니다.

### 이미지 빌드·Job 생성

1. Artifact Registry에 Docker 저장소를 준비합니다.
2. 아래 자리표시자를 실제 값으로 바꾸고 **저장소 루트**에서 빌드합니다.

```bash
cd /path/to/ITHome-News-Collector

gcloud builds submit . --project=PROJECT_ID \
  --tag=us-central1-docker.pkg.dev/PROJECT_ID/REPOSITORY/ithome-news:VERSION
```

3. Cloud Run Job에 위 이미지를 지정하고 실행용 서비스 계정·환경변수·Secret을 연결합니다. 업데이트할 때는 새 VERSION으로 빌드한 이미지를 Job에 지정합니다.
4. 초기 운영값 예시: 1 vCPU, 1 GiB, 태스크 1, 병렬 1, 제한 시간 30분, 작업 재시도 0. 기사량에 맞춰 조정합니다.
5. 첫 발송은 `MAIL_TO`를 본인 주소로 설정해 확인합니다. 실제 API 사용과 메일 발송이 발생합니다.
6. 확인 후 Scheduler를 연결합니다. 예: `15 7 * * *`, 시간대 `Asia/Shanghai`.

Mac에서 직접 Docker 이미지를 빌드한다면 Cloud Run용 `linux/amd64`를 지정합니다. Cloud Build는 위 명령을 사용합니다.

| 계정 | 필요한 역할 |
|---|---|
| Job 실행 계정 | 대상 버킷 Storage Object User, 사용 Secret의 Secret Manager Secret Accessor |
| Scheduler 계정 | 대상 Job의 Cloud Run Invoker |
| 빌드·배포 계정 | 이미지 업로드·Job 배포 권한 |

## 6. 저장 위치와 문제 해결

모든 경로는 `<GCS_PREFIX>/` 아래입니다.

| 경로 | 내용 |
|---|---|
| `raw/<날짜>/<실행ID>/` | 수집 원문·수집 상태 |
| `results/<날짜>/<버전ID>/` | TXT·Excel·JSONL·메일 미리보기·사용 설정 |
| `cache/<해시>.json` | 기사별 성공 번역 캐시 |
| `state/reports/<날짜>.json` | 원래 일간 보고서 참조 |
| `state/revisions/<날짜>/<버전ID>.json` | 새 버전의 참조·체크섬 |
| `state/mail/…` | 수신자별 발송 기록 |
| `state/locks/<날짜>.json` | 날짜별 실행 잠금 |

수집 불완전·번역 누락이 있으면 부분 결과만 저장하고 정상 일간 메일은 보내지 않습니다. 저장 결과의 체크섬을 확인한 뒤 발송합니다. 원본 사이트에서 누락·삭제한 기사까지 복원하는 기능은 아닙니다.

| 종료 코드 | 의미 | 다음 행동 |
|---|---|---|
| `0` | 해당 모드 완료 | rebuild/render/preview는 메일을 보내지 않는 것이 정상 |
| `1` | 설정·저장소·예상 밖 오류 | 환경변수와 Cloud Logging 확인 |
| `2` | 불완전 수집·번역 또는 저장 보고서 없음 | 해당 날짜를 다시 처리 |
| `3` | 발송 여부 확인 필요 | 실제 수신 여부 확인 후 필요한 수신자만 재발송 |
| `4` | 날짜 잠금 존재 | 기존 실행이 종료됐는지 확인 |

**메일이 오지 않았을 때:** Cloud Run 실행 결과와 Cloud Logging부터 확인하세요. 실패 알림은 Cloud Monitoring에서 별도로 설정합니다. 기본 실행은 전날만 처리하므로 실패한 날짜는 `--date`로 직접 재실행해야 합니다.

**잠금이 남았을 때:** Cloud Run에서 해당 실행이 끝난 것을 확인한 뒤 `state/locks/<날짜>.json`만 삭제하고 재실행합니다. 강제 종료·시간 초과의 잠금은 자동 만료되지 않습니다.

**발송 상태가 `sending`일 때:** 현재는 SMTP 연결·인증 오류도 이 상태로 남을 수 있습니다. 제공업체 로그·수신 여부를 확인하고, 받지 못했다면 `MAIL_TO`를 해당 수신자로 제한한 뒤 새 `--resend-id`로 보내세요. `sent`는 SMTP 서버 수락을 뜻합니다.

`state/`·`cache/`에는 결과물용 자동 삭제 규칙을 적용하지 마세요. 수정본을 다시 출력하거나 보내려면 해당 `results/` 파일도 남아 있어야 합니다.


### 기사 404·410 때문에 중단된 경우

기사 본문 요청의 HTTP **404(Not Found)·410(Gone)**은 해당 기사만 건너뛰고 정상 기사의 번역·분류·메일 발송을 계속합니다. 즉시 재시도하지 않으며, 건너뛴 링크는 일반 수집 오류와 분리합니다.

- GCS의 `raw/<날짜>/<실행ID>/skipped_articles.json`에 URL·기사 ID·HTTP 상태를 남깁니다. 수집 manifest와 Excel의 `Skipped` 시트에서도 확인할 수 있습니다.
- 메일 상단에 `접근 불가 링크 N건 건너뜀 (HTTP 404/410)`을 표시합니다. 모든 링크가 접근 불가이면 그 사유를 담은 빈 보고서를 보냅니다.
- 타임아웃·403·429·5xx·본문 파싱 실패·목록 수집 오류는 계속 발송을 중단시킵니다.

이 수정은 **새 이미지를 빌드하고 Cloud Run Job에 적용한 뒤** 동작합니다. 기존 실패 결과는 바뀌지 않으므로 원래 수집 대상 날짜로 다시 실행하세요. 예를 들어 대상 날짜가 2026-11-28이었다면 Job 인수는 `--date 2026-11-28`입니다. 완성 보고서가 없는 실패 건에는 `resend`가 아니라 기본 모드를 사용합니다.

## 7. 로컬 테스트

```bash
cd /path/to/ITHome-News-Collector
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

GCS·모델·SMTP는 모의 처리합니다. 수정본 저장·기존 보고서 유지·캐시·모델 없는 재출력·미리보기·중복 발송 방지·메일 구성을 검사합니다. 실제 배포 권한·모델 접근·SMTP 연결·메일 앱별 화면은 배포 환경에서 별도 확인해야 합니다.
