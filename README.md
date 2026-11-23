# ITHome Cloud Run 배포본

이 폴더는 컨테이너 빌드용 소스다. 기존 로컬 프로그램과 분리되어 있다. 실제 Google Cloud 업로드·실행·메일 발송은 아직 하지 않았다.

## 콘솔 환경변수

Cloud Run Job → 설정 편집 → 컨테이너 → 변수 및 보안 비밀에서 설정한다.
일반 설정은 환경변수, 비밀 정보는 기존 Secret Manager 항목을 참조한다.
환경변수 이름은 아래 표와 정확히 일치해야 한다. Secret 자체의 이름은 달라도 된다.

| 이름 | 종류 | 값 |
|---|---|---|
| `GCS_BUCKET` | 일반, 필수 | 결과 버킷 이름만. `gs://`나 경로 제외 |
| `GCS_PREFIX` | 일반, 선택 | 공통 경로. 미설정이면 루트. 예: `ithome` |
| `OPENAI_API_KEY` | Secret, 번역 시 필수 | 기존 OpenAI 키 Secret 참조 |
| `OPENAI_MODEL` | 일반, 선택 | 기본 `gpt-6-astra` |
| `OPENAI_REASONING_EFFORT` | 일반, 선택 | 기본 `medium` |
| `OPENAI_TIMEOUT` | 일반, 선택 | 배치 HTTP 읽기 제한 초. 기본 `300` |
| `BATCH_SIZE` | 일반, 선택 | 기본 `4` |
| `SMTP_HOST` | 일반, 필수 | 메일 제공업체 SMTP 호스트 |
| `SMTP_PORT` | 일반, 필수 | SSL은 보통 `465`, STARTTLS는 보통 `587` |
| `SMTP_SECURITY` | 일반, 선택 | `ssl`(기본) 또는 `starttls`. 제공업체 설정과 일치시킬 것 |
| `SMTP_USER` | 일반, 필수 | SMTP 로그인 계정 |
| `SMTP_PASSWORD` | Secret, 필수 | SMTP 비밀번호 또는 앱 인증코드 Secret 참조 |
| `MAIL_FROM` | 일반, 필수 | 발신 이메일 주소만 |
| `MAIL_TO` | 일반, 필수 | 수신 이메일 주소들, 쉼표 구분. 표시 이름 제외 |

Google Cloud 경로를 하드코딩할 필요는 없다. 원하면 `job.py` 상단의 빈 `GCS_BUCKET`, `GCS_PREFIX`에 주석에 따라 입력할 수 있다. 환경변수가 우선한다. 서비스 계정은 Job의 보안 탭에서 연결하며 JSON 키 파일은 사용하지 않는다.
현재 SMTP 코드는 로그인+비밀번호/앱 인증코드 방식이다. OAuth 전용 메일 서비스에는 별도 인증 구현이 필요하다.

## 포함 파일

- `job.py`: API 호출, 저장, 중복 실행 제어, 메일 발송
- `processing.py`: 기존 프로그램에서 유지한 입력 검증·배치·분류 검증·출력 함수
- `crawler.py`, `excel_utils.py`: 기존 수집 및 XLSX 처리
- `prompts/`, `schemas/`, `templates/`: 기존 파일 그대로
- `Dockerfile`, `requirements.txt`: 이미지 빌드
- `.dockerignore`, `.gcloudignore`: 허용된 실행 파일만 빌드 및 업로드

원본 실행 결과, 캐시, DeepSeek 코드, Codex 로그인 파일, API 키는 포함하지 않는다.
기존 MD를 그대로 사용하며 추가 검색 지침과 웹 검색 도구는 연결하지 않았다. 프롬프트의 검색 허용 문구만으로 API에 실제 검색 기능이 생기지는 않는다.

## 이미지 업로드와 Job 생성

1. 이 폴더를 빌드 대상으로 사용한다. Artifact Registry에서 Docker 저장소를 먼저 만든다.
2. 아래 명령의 `PROJECT_ID`, `REPOSITORY`, `VERSION`을 실제 값으로 바꾼다. 로그인한 gcloud 환경 또는 Cloud Shell에서 실행한다.

```sh
gcloud builds submit . --project=PROJECT_ID --tag=us-central1-docker.pkg.dev/PROJECT_ID/REPOSITORY/ithome-news:VERSION
```

3. Cloud Run → Jobs에서 위 이미지로 작업을 만든다. 실행용 서비스 계정을 연결하고 환경변수·Secret 참조를 설정한다.
4. 처음에는 1 vCPU, 1 GiB, 태스크 수 1, 병렬 수 1, 제한 시간 30분, 작업 재시도 0으로 설정한다. 기사량에 따라 제한 시간을 늘린다.
5. 첫 실행은 `MAIL_TO`를 본인 주소로 설정한다. 실행하면 실제 API 비용과 메일 발송이 발생한다.
6. 수동 검증 후 Scheduler를 연결한다. 예: `15 7 * * *`, `Asia/Shanghai`.

Mac에서 직접 이미지를 빌드한다면 Cloud Run용 `linux/amd64` 플랫폼을 지정한다. Cloud Build를 쓰면 Mac CPU 종류에 맞춰 별도로 빌드할 필요가 없다.

## 실행 모드

Cloud Run의 명령은 기본 ENTRYPOINT 그대로 두고, 필요한 경우 인수만 지정한다.

- 기본 인수 없음: 중국 시간 기준 전날 수집 → 번역·분류 → 저장 → 발송.
- `--date 2026-11-22`: 지정한 과거 날짜 처리.
- `--mode resend --date 2026-11-22`: 완성된 저장 결과만 사용. 크롤링·API 호출 없음. 이미 발송한 수신자는 건너뜀. 새 수신자에게 보내거나 미발송 건을 이어서 처리할 때 사용.
- `--mode resend --date 2026-11-22 --resend-id approved-1`: 같은 결과를 의도적으로 다시 발송. 같은 resend-id로 재실행하면 중복 발송을 막음. 다른 ID는 새로운 발송이므로 주의.

오늘·미래 날짜는 거부한다. 해당 날짜의 완성 보고서가 이미 있으면 기본 모드도 그 보고서를 재사용한다. 수집·번역 실패 시 다음 실행에서 다시 수집하고 성공한 번역 캐시를 재사용한다. 본문·프롬프트·모델·추리 강도·스키마가 바뀌면 캐시를 재사용하지 않는다.

## 저장 구조

```text
<GCS_PREFIX>/raw/<기사 날짜>/<실행 ID>/
<GCS_PREFIX>/results/<기사 날짜>/<실행 ID>/
<GCS_PREFIX>/cache/<내용 해시>.json
<GCS_PREFIX>/state/reports/<기사 날짜>.json
<GCS_PREFIX>/state/locks/<기사 날짜>.json
<GCS_PREFIX>/state/mail/<기사 날짜>/<발송 구분 해시>/<수신자 해시>.json
```

메일에는 news.txt의 내용을 본문으로 넣고 news.txt와 classified.xlsx를 첨부한다. 발송 전에 GCS 완성본의 체크섬을 확인한다. 수신자별로 따로 발송해 수신자 목록을 노출하지 않는다.
수집 완료·닫힌 날짜 구간·건수·번역 완전성을 모두 확인하며, 누락 시 부분 결과만 저장하고 정상 일간 메일은 보내지 않는다. 정상 수집된 기사 0건은 빈 분류 목록으로 발송한다.
크롤러의 완전성은 목록 탐색 기준이다. 원본 사이트가 누락·삭제한 기사까지 보장할 수는 없다.

## 중복 실행과 발송 불확실성

- GCS generation 조건부 생성으로 날짜별 잠금을 잡는다. 수신자가 달라도 같은 날짜의 실행은 겹치지 않는다.
- 정상 종료·처리 오류 시 잠금을 해제한다. 강제 종료나 시간 초과 시에는 잠금이 남는다. 자동 만료시키지 않는다.
- 잠금이 남으면 **Cloud Run에서 해당 실행이 종료된 것을 먼저 확인한 뒤** Storage의 `state/locks/<날짜>.json`만 삭제하고 다시 실행한다. 실행 중인 작업의 잠금을 삭제하면 안 된다.
- SMTP 호출 전에 수신자별 `sending` 상태를 저장한다. SMTP 수락 후 `sent`로 바꾼다.
- SMTP 도중 오류, 또는 발송 후 상태 저장 전 중단은 `sending`으로 남는다. 자동 재발송을 막고 종료 코드 3으로 알린다. `sent`는 SMTP 서버의 수락을 뜻하며 실제 수신함 도착을 보장하지 않는다.
- `sending` 상태는 보낸 편지함·제공업체 로그·수신 여부를 확인한다. 받지 못한 것이 확인되어 다시 보내려면 `MAIL_TO`를 해당 수신자로 제한하고 명시적인 새 `--resend-id`로 실행한다. 성공한 다른 수신자까지 다시 보내지 않도록 주의한다.
- SMTP 자체에 원자적인 정확히 한 번 발송 기능이 없으므로, 불확실할 때 자동으로 재시도하지 않는 정책이다.
- `state/`와 `cache/`에는 결과물 30일 자동 삭제 규칙을 적용하지 않는다. 발송 기록을 삭제하면 중복 방지가 사라진다.

## 종료 코드와 로그

| 코드 | 의미 |
|---|---|
| 0 | SMTP 수락 완료 또는 이미 발송하여 건너뜀 |
| 1 | 설정·저장소·예상하지 못한 실행 오류 |
| 2 | 수집/번역 불완전 또는 저장된 완성 보고서 없음 |
| 3 | 발송 여부 불확실, 수동 확인 필요 |
| 4 | 날짜 잠금 존재, 실행 상태 확인 필요 |

Cloud Logging에 배치 실패·API 토큰 사용량·발송 상태·종료 코드를 남긴다. 인증 정보 유출 방지를 위해 외부 예외 본문은 로그에 넣지 않는다. Job 실패 알림은 Cloud Monitoring에서 별도로 설정한다.

## 권한

- 실행용 계정: 해당 버킷의 Storage Object User, 사용 Secret의 Secret Manager Secret Accessor.
- Scheduler 계정: 대상 Job의 Cloud Run Invoker.
- 빌드·배포 계정: 이미지 업로드 및 배포 권한은 별도.

## 검증 범위

로컬 테스트는 외부 호출을 모의 처리하여 배치 실패 후 계속 처리, 캐시 재사용, 불완전 결과 발송 차단, 잠금, 발송 기록, 재발송을 확인한다. 실제 Google Cloud 권한·API 모델 접근·SMTP 연결·이미지 빌드는 배포 환경에서 추가 확인해야 한다.
