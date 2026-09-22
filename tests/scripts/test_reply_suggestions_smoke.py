"""reply-suggestion smoke script의 키 경로·자식 실행·출력 규약 시험.

scripts test layer는 제품 계층을 하나도 import하지 않는다. 여기서는 script 모듈이 이미
노출한 surface(설정 읽기, 합성 요청 조립, 계획 줄, 자식 결과 중계)만 쓴다. 실제 SDK
호출과 adapter 반환값 검증은 integration layer가 맡는다.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from scripts import reply_suggestions_smoke as smoke


def _key_name() -> str:
    return smoke._config().api_key_env


def _completed(
    stdout: str, stderr: str = "", returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["child"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def test_child_without_execute_prints_the_plan_and_touches_nothing(monkeypatch, capsys) -> None:
    def explode(*args, **kwargs):
        raise AssertionError("--execute 없는 --child는 아무것도 호출하면 안 된다")

    monkeypatch.setattr(smoke, "build_author_client", explode)
    monkeypatch.setattr(smoke.subprocess, "run", explode)

    assert smoke.main(["--child"]) == smoke.EXIT_OK

    out = capsys.readouterr().out
    assert "[plan] operation=generate-reply-suggestions" in out
    assert "live 미실행" in out


def test_child_execute_without_a_key_refuses_before_calling(monkeypatch, capsys) -> None:
    name = _key_name()
    monkeypatch.delenv(name, raising=False)

    def explode(*args, **kwargs):
        raise AssertionError("키가 없으면 호출 계획만 보고 끝나야 한다")

    monkeypatch.setattr(smoke, "build_author_client", explode)

    assert smoke.main(["--execute", "--child"]) == smoke.EXIT_REFUSED

    out = capsys.readouterr().out
    assert "미설정" in out
    assert name in out


def test_process_environment_key_wins_over_an_explicit_env_file(monkeypatch, tmp_path) -> None:
    name = _key_name()
    monkeypatch.setenv(name, "from-process-environment")
    env_file = tmp_path / "smoke.env"
    env_file.write_text(f"{name}=from-file\n", encoding="utf-8")

    assert smoke._provider_key(name, env_file) == ("from-process-environment", None)


def test_explicit_env_file_is_the_only_dotenv_fallback(monkeypatch, tmp_path) -> None:
    name = _key_name()
    monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / "smoke.env"
    env_file.write_text(f"OTHER_KEY=other\n{name}=from-file\n", encoding="utf-8")

    assert smoke._provider_key(name, env_file) == ("from-file", env_file.resolve())


def test_only_the_named_key_is_read_and_a_missing_file_is_no_source(monkeypatch, tmp_path) -> None:
    name = _key_name()
    monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / "smoke.env"
    env_file.write_text("OTHER_KEY=other\n", encoding="utf-8")

    assert smoke._provider_key(name, env_file) == (None, None)
    assert smoke._provider_key(name, tmp_path / "missing.env") == (None, None)


def test_without_env_file_no_dotenv_is_read(monkeypatch) -> None:
    name = _key_name()
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        smoke, "dotenv_values", lambda *args, **kwargs: pytest.fail("dotenv를 읽으면 안 된다")
    )

    assert smoke._provider_key(name, None) == (None, None)


def test_child_environment_carries_one_key_and_allowlisted_vars_only(monkeypatch) -> None:
    name = _key_name()
    monkeypatch.setenv("RQC_SMOKE_PARENT_ONLY", "must-not-travel")
    monkeypatch.setenv("PATH", "/usr/bin")

    environment = smoke._child_environment(name, "child-key")

    assert environment[name] == "child-key"
    assert environment["PATH"] == "/usr/bin"
    assert "RQC_SMOKE_PARENT_ONLY" not in environment
    assert set(environment) <= {*smoke._CHILD_ENV_ALLOWLIST, name}


def test_unparsed_child_stdout_becomes_a_stable_reason_code(capsys) -> None:
    code = smoke._relay_child_result(
        _completed(
            stdout='Traceback (most recent call last):\n  File "child.py", line 1\n',
            stderr="GeminiNativeAuthorError: provider refused; key=leaky",
            returncode=1,
        )
    )

    captured = capsys.readouterr()
    assert code == smoke.EXIT_FAILED
    assert json.loads(captured.out.splitlines()[0])["reasonCode"] == "CHILD_OUTPUT_UNPARSED"
    assert "Traceback" not in captured.out
    assert "leaky" not in captured.out + captured.err


def test_child_stderr_is_never_reechoed_verbatim(capsys) -> None:
    child_payload = json.dumps({"status": "ready", "reasonCode": None, "replyTextIncluded": False})

    code = smoke._relay_child_result(
        _completed(
            stdout=child_payload,
            stderr="GeminiNativeAuthorError: transient transport reset",
            returncode=0,
        )
    )

    captured = capsys.readouterr()
    assert code == smoke.EXIT_OK
    assert json.loads(captured.out.splitlines()[0]) == json.loads(child_payload)
    assert "GeminiNativeAuthorError" not in captured.out + captured.err


def test_a_failed_child_payload_keeps_its_exit_code(capsys) -> None:
    child_payload = json.dumps({"status": "unavailable", "reasonCode": "TIMEOUT"})

    code = smoke._relay_child_result(_completed(stdout=child_payload, returncode=1))

    captured = capsys.readouterr()
    assert code == smoke.EXIT_FAILED
    assert json.loads(captured.out.splitlines()[0])["reasonCode"] == "TIMEOUT"


def test_plan_keeps_the_sdk_cleanup_window_out_of_the_result_deadline() -> None:
    config = smoke._config()
    lines = "\n".join(smoke._plan_lines(config, smoke._synthetic_request(config)))

    assert f"timeoutSeconds={config.timeout_seconds}" in lines
    assert f"executionDeadlineSeconds={smoke.EXECUTION_DEADLINE_SECONDS}" in lines
    assert "SDK 정리 시간은 별도" in lines
    assert f"maxOutputTokens={config.max_output_tokens}" in lines
    assert f"reasoningEffort={config.reasoning_effort}" in lines
