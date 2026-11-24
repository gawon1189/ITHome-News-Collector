import json
import shutil
import subprocess
import tempfile
from pathlib import Path

codex = shutil.which("codex")
if codex is None:
    raise SystemExit("codex를 찾지 못했습니다. CLI 설치와 PATH를 확인하세요.")

schema = {
    "type": "object",
    "properties": {"message": {"type": "string"}},
    "required": ["message"],
    "additionalProperties": False,
}

project = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="codex-check-") as tmp:
    folder = Path(tmp)
    schema_path = folder / "schema.json"
    result_path = folder / "result.json"
    schema_path.write_text(json.dumps(schema), encoding="utf-8")

    command = [
        codex, "exec",
        "--model", "gpt-6.2-sol",
        "-c", 'model_reasoning_effort="xhigh"',
        "--sandbox", "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        "--output-schema", str(schema_path),
        "--output-last-message", str(result_path),
        "-",  # stdin으로 프롬프트 전달
    ]

    try:
        completed = subprocess.run(
            command,
            input="도구나 파일을 사용하지 말고 message에 '연결 확인 완료'를 반환하세요.",
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=project,
            timeout=180,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise SystemExit("180초 제한을 넘었습니다. 로그인·네트워크·사용 한도를 확인하세요.")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Codex 실패 (종료 코드 {exc.returncode}):\n{exc.stderr}")

    if not result_path.exists():
        raise SystemExit(f"최종 응답 파일이 없습니다.\n{completed.stderr}")
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise SystemExit(f"결과 파일 읽기 실패: {exc}")
    if not isinstance(result, dict) or not isinstance(result.get("message"), str):
        raise SystemExit("예상한 JSON 형식이 아닙니다.")
    print(result["message"])
