"""Live transport smoke for one synthetic reply-suggestion set (task 1).

This checks transport only: the model ID, the pinned thinking level, native structured
output, schema pass, usage and latency for one synthetic turn input set. There is no
quality judge, no assessment wait, no database and no content registry read. The synthetic
prompt is built inline so the task 2 renderer is not a dependency, and its wording is
deliberately not the authored frame copy.

The provider key comes from the process environment first; only when it is absent does an
explicit --env-file supply a dotenv fallback, and only that one key reaches the child process
environment. Nothing here prints the key, the prompt or the returned sentences. Without
--execute the script prints the call plan and makes no network call, --child included.

EXECUTION_DEADLINE_SECONDS bounds the caller's wait for a parsed result, not the whole call.
Cancelling a stalled stream still passes through SDK cleanup, which is kept alive through
cancellation, so the reported wall time can exceed the deadline. HARD_WALL_SECONDS, enforced
by killing the child process, is the only bound on that cleanup.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.reply_suggestions import (
    REPLY_SUGGESTIONS_COUNT,
    REPLY_SUGGESTIONS_MAX_CHARS,
    REPLY_SUGGESTIONS_MIN_CHARS,
    REPLY_SUGGESTIONS_SCHEMA,
    REPLY_SUGGESTIONS_SCHEMA_VERSION,
    InvalidReplySuggestions,
    validate_reply_texts,
)
from relationship_quest_chat.ports.author import (
    AsyncStructuredAuthorClient,
    AuthorClientError,
    StructuredAuthorRequest,
)

SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parents[1]
MODEL_CONFIG_REVISION = "reply-suggester-gemini-3-5-flash-lite-native-minimal-v1"
OPERATION_NAME = "generate-reply-suggestions"
EXECUTION_DEADLINE_SECONDS = 3.0
HARD_WALL_SECONDS = 60.0

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

# 합성 입력이다. 실제 지시문·장면 문구는 task 2의 frame이 소유한다.
SYNTHETIC_TURN_NO = 3
SYNTHETIC_ASSESSED_THROUGH_TURN = 2
SYNTHETIC_INSTRUCTION = (
    "직전 캐릭터 발화에 답할 한국어 발화 세 개를 서로 다른 방향으로 쓴다. "
    "확인되지 않은 취향·경험·약속을 만들어 내지 않는다. "
    "지문·행동 묘사를 붙이지 않는다. "
    "설명 없이 지정된 JSON만 반환한다."
)
SYNTHETIC_DATA_BLOCK = (
    "캐릭터 이름: 서연\n"
    "말투: 편안한 존댓말, 짧은 문장\n"
    "공개 성향: 낯을 조금 가리지만 대화를 이어가려 한다\n"
    "장면: 첫 만남 뒤 두 번째 약속, 카페 창가\n"
    "관계 단계: 호감 형성\n"
    "로컬 경계: 신체 접촉 묘사와 지문을 쓰지 않는다\n"
    "긍정 행동 기준: 상대 말에 대한 존중 있는 호기심\n"
    "기준 턴: basedOnTurnNo=" + str(SYNTHETIC_TURN_NO) + "\n"
    "평가 반영 워터마크: assessedThroughTurn=" + str(SYNTHETIC_ASSESSED_THROUGH_TURN) + "\n"
    "직전 사용자 발화: 어제 말한 전시, 주말까지 한대요.\n"
    "확정 캐릭터 응답: 오, 그럼 주말에 붐비겠네. 나는 토요일 오전이 좋아.\n"
    "최근 이력: 사용자=바람 많이 불었죠? / 캐릭터=응, 창가라서 더 그런가 봐."
)


def _config():
    return LocalModelConfigRegistry(REPO_ROOT / "data" / "models").resolve(MODEL_CONFIG_REVISION)


def _synthetic_request(config) -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, SYNTHETIC_INSTRUCTION),
            ChatMessage(ChatRole.USER, SYNTHETIC_DATA_BLOCK),
        ),
        response_schema_version=REPLY_SUGGESTIONS_SCHEMA_VERSION,
        response_schema=REPLY_SUGGESTIONS_SCHEMA,
        model_config_version=config.config_version,
        operation_name=OPERATION_NAME,
    )


def _plan_lines(config, request: StructuredAuthorRequest) -> list[str]:
    prompt_chars = sum(len(message.content) for message in request.messages)
    return [
        "[plan] 합성 입력 한 세트의 transport·usage·latency만 확인한다. quality judge 없음.",
        f"[plan] operation={request.operation_name}",
        f"[plan] basedOnTurnNo={SYNTHETIC_TURN_NO}"
        f" assessedThroughTurn={SYNTHETIC_ASSESSED_THROUGH_TURN}",
        f"[plan] modelConfigVersion={config.config_version}",
        f"[plan] provider={config.provider} endpoint={config.endpoint} model={config.model}",
        f"[plan] reasoningEffort={config.reasoning_effort}"
        f" maxOutputTokens={config.max_output_tokens}"
        f" timeoutSeconds={config.timeout_seconds}",
        f"[plan] responseSchemaVersion={request.response_schema_version}"
        f" replies={REPLY_SUGGESTIONS_COUNT}"
        f" minChars={REPLY_SUGGESTIONS_MIN_CHARS} maxChars={REPLY_SUGGESTIONS_MAX_CHARS}",
        f"[plan] executionDeadlineSeconds={EXECUTION_DEADLINE_SECONDS}"
        f" hardWallSeconds={HARD_WALL_SECONDS}"
        " (deadline은 결과 대기 한계이며 SDK 정리 시간은 별도)",
        f"[plan] messages={len(request.messages)} promptChars={prompt_chars}",
        f"[plan] schemaProperties={sorted(request.response_schema)}",
    ]


def _provider_key(name: str, env_file: Path | None) -> tuple[str | None, Path | None]:
    """The process environment wins; an explicit --env-file is the only dotenv fallback.

    Reading the one named key is the whole contract: every other .env value stays
    unread, and a run without --env-file never touches a .env on disk.
    """

    value = os.environ.get(name)
    if isinstance(value, str) and value.strip():
        return value.strip(), None
    if env_file is None or not env_file.is_file():
        return None, None
    value = dotenv_values(env_file).get(name)
    if isinstance(value, str) and value.strip():
        return value.strip(), env_file.resolve()
    return None, None


def _key_source(env_path: Path | None) -> str:
    return "process environment" if env_path is None else f"--env-file {env_path}"


# 자식 프로세스에는 이 스크립트가 필요로 하는 변수와 provider 키 하나만 넘긴다.
# .env 전체나 부모 process 환경 전체를 자식에게 복사하지 않는다.
_CHILD_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
)


def _child_environment(name: str, key: str) -> dict[str, str]:
    environment = {
        allow: os.environ[allow] for allow in _CHILD_ENV_ALLOWLIST if allow in os.environ
    }
    environment[name] = key
    return environment


def _result(config, *, status: str, reason_code: str | None, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": status,
        "reasonCode": reason_code,
        "operation": OPERATION_NAME,
        "basedOnTurnNo": SYNTHETIC_TURN_NO,
        "modelConfigVersion": config.config_version,
        "provider": config.provider,
        "endpoint": config.endpoint,
        "model": config.model,
        "reasoningEffort": config.reasoning_effort,
        "responseSchemaVersion": REPLY_SUGGESTIONS_SCHEMA_VERSION,
        "executionDeadlineSeconds": EXECUTION_DEADLINE_SECONDS,
        "replyTextIncluded": False,
    }
    payload.update(extra)
    return payload


async def _aclose(client: object) -> None:
    """닫을 수 있는 client만 닫는다. 없는 구현은 그대로 둔다."""

    aclose = getattr(client, "aclose", None)
    if callable(aclose):
        await aclose()


async def _call(config, api_key: str, request: StructuredAuthorRequest) -> tuple[dict, int]:
    """한 번 호출하고, 성공·실패·취소 어느 쪽으로 끝나도 transport를 닫는다."""

    client = build_author_client(config=config, api_key=api_key)
    try:
        return await _call_with_client(config, client, request)
    finally:
        await _aclose(client)


async def _call_with_client(
    config, client: object, request: StructuredAuthorRequest
) -> tuple[dict, int]:
    if not isinstance(client, AsyncStructuredAuthorClient):
        return (
            _result(config, status="unavailable", reason_code="TRANSPORT_UNSUPPORTED"),
            EXIT_FAILED,
        )
    started = time.monotonic()
    try:
        completion = await asyncio.wait_for(
            client.complete_structured_async(request), timeout=EXECUTION_DEADLINE_SECONDS
        )
    except TimeoutError:
        return (
            _result(
                config,
                status="unavailable",
                reason_code="TIMEOUT",
                wallMs=round((time.monotonic() - started) * 1000),
            ),
            EXIT_FAILED,
        )
    except AuthorClientError as error:
        return (
            _result(
                config,
                status="unavailable",
                reason_code="PROVIDER_UNAVAILABLE",
                failureKind=error.failure_kind,
                retryable=error.retryable,
                wallMs=round((time.monotonic() - started) * 1000),
            ),
            EXIT_FAILED,
        )
    wall_ms = round((time.monotonic() - started) * 1000)
    metadata = dict(completion.response_metadata or {})
    common = {
        "providerLatencyMs": completion.provider_latency_ms,
        "wallMs": wall_ms,
        "finishReason": metadata.get("finishReason"),
        "usage": completion.usage,
        "responseId": completion.response_id,
    }
    try:
        texts = validate_reply_texts(completion.payload)
    except InvalidReplySuggestions:
        return (
            _result(
                config,
                status="unavailable",
                reason_code="INVALID_OUTPUT",
                schemaPassed=False,
                **common,
            ),
            EXIT_FAILED,
        )
    return (
        _result(
            config,
            status="ready",
            reason_code=None,
            schemaPassed=True,
            replyCount=len(texts),
            replyCharCounts=[len(text) for text in texts],
            **common,
        ),
        EXIT_OK,
    )


def _run_live(config, api_key: str) -> int:
    """자식 프로세스 안에서 실제 호출 한 번만 수행한다."""

    payload, code = asyncio.run(_call(config, api_key, _synthetic_request(config)))
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return code


def _parse_child_payload(stdout: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or "status" not in payload:
        return None
    return payload


def _relay_child_result(completed: subprocess.CompletedProcess[str]) -> int:
    """자식의 JSON 결과만 옮긴다. 자식의 raw stderr는 재출력하지 않는다.

    예상외 실패의 스택·문구는 그대로 부모 stdout/stderr로 새어 나가면 안 되므로
    안정된 reasonCode 하나로 요약한다.
    """

    payload = _parse_child_payload(completed.stdout)
    if payload is None:
        print(json.dumps({"status": "unavailable", "reasonCode": "CHILD_OUTPUT_UNPARSED"}))
        return EXIT_FAILED
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    if completed.stderr.strip():
        print("[info] child stderr는 재출력하지 않는다. status·reasonCode만 본다.")
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="합성 입력 한 세트의 reply-suggestion transport를 확인한다.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="provider를 실제로 한 번 호출한다. 없으면 호출 계획만 출력한다.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help=(
            "process 환경에 키가 없을 때만 쓰는 명시 dotenv 경로. "
            "지정하지 않으면 .env를 읽지 않는다."
        ),
    )
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    config = _config()
    request = _synthetic_request(config)
    # 자식의 live 실행에서만 계획을 생략한다. stdout이 JSON payload 한 줄로 남아야
    # 부모가 그대로 파싱할 수 있다.
    if not (args.execute and args.child):
        for line in _plan_lines(config, request):
            print(line)
    if not args.execute:
        print("[info] live 미실행: 계획만 출력했다. 실제 호출은 --execute.")
        return EXIT_OK
    key, env_path = _provider_key(config.api_key_env, args.env_file)
    if key is None:
        print(f"[refused] {config.api_key_env} 미설정: live 호출을 실행하지 않았다.")
        return EXIT_REFUSED
    if args.child:
        return _run_live(config, key)
    print(f"[info] live 실행: key source={_key_source(env_path)} (값은 출력하지 않는다)")
    child_env = _child_environment(config.api_key_env, key)
    try:
        completed = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--execute", "--child"],
            cwd=REPO_ROOT,
            env=child_env,
            capture_output=True,
            text=True,
            timeout=HARD_WALL_SECONDS,
        )
    except subprocess.TimeoutExpired:
        print(
            json.dumps(
                {
                    "status": "unavailable",
                    "reasonCode": "TIMEOUT",
                    "hardWallSeconds": HARD_WALL_SECONDS,
                }
            )
        )
        return EXIT_FAILED
    return _relay_child_result(completed)


if __name__ == "__main__":
    sys.exit(main())
