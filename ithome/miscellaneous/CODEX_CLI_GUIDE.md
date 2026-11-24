# 로컬 뉴스 프로그램의 Codex 연결 확인

현재 사용법은 [로컬 README](../README.md)를 기준으로 합니다. 이 문서는 설치된 CLI를 프로그램에서 찾고 호출할 수 있는지 확인하는 보조 안내입니다.

## 1. 실행 환경 확인

사용 중인 Python/Conda 환경을 활성화한 뒤 실행합니다.

```bash
cd /path/to/ITHome-News-Collector/ithome
command -v codex
codex --version
codex login status
python -c 'import shutil; print(shutil.which("codex"))'
```

마지막 결과가 `None`이면 현재 Python 환경에서 CLI를 찾지 못합니다. 터미널의 PATH를 확인하거나 프로그램에 실제 실행 파일 경로를 지정하세요.

```bash
python process_news.py runs/<수집폴더> --codex /실제/경로/codex --limit 1
```

CLI가 설치되어 있지 않다면 [공식 Codex CLI 안내](https://developers.openai.com/codex/cli/)를 참고하세요.

## 2. 로그인과 기사 한 건 확인

```bash
# 로그인이 필요한 경우
codex login

# 기사 한 건으로 실제 분류·번역 확인
python process_news.py runs/<수집폴더> --limit 1
```

이 프로그램은 `codex exec`를 호출합니다. 현재 코드 기본값은 `gpt-6.2-sol` / `xhigh`이며, `--model`·`--effort`로 변경할 수 있습니다. 실제 호출은 사용량을 소모합니다. 모델 접근 오류가 나면 해당 계정에서 사용할 수 있는 모델 설정을 확인하세요.

## 3. 문제별 확인 위치

| 증상 | 확인할 곳 |
|---|---|
| CLI 없음 | `command -v codex`, Python의 `shutil.which` 결과 |
| 로그인 실패 | `codex login status` |
| 모델·사용 한도 오류 | 결과 폴더의 `logs/`, 계정 상태 |
| 오래 걸리거나 시간 초과 | `--timeout 600`으로 조정, 해당 배치 로그 확인 |
| 결과 JSON 오류 | `errors.json`, 해당 배치 로그 확인 후 재실행 |

성공 결과는 캐시에 저장합니다. 실패한 실행의 재개와 모델 호출 없는 재출력은 [README의 재개 안내](../README.md#3-새-기사-갱신--실패-재개)를 참고하세요.
