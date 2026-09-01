"""Thin explicit-opt-in wrapper for the one-turn live-provider canary."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from relationship_quest_chat.operations.canary import CanaryError, run_provider_canary

EXIT_FAILED = 1
EXIT_REFUSED = 2
HARD_WALL_SECONDS = 180.0
TERMINATE_GRACE_SECONDS = 1.0
_CHILD_MARKER = "RQC_PROVIDER_CANARY_CHILD"
_MAX_CHILD_OUTPUT_BYTES = 4096
_MAX_CHILD_REQUEST_CHARS = 16 * 1024
_ALLOWED_CHILD_ERROR_CODES = frozenset(
    {
        "ASSESSMENT_BATCH_INVALID",
        "ASSESSMENT_FAILURE_BUDGET_EXCEEDED",
        "ASSESSMENT_PROJECTION_INVALID",
        "BASE_URL_INVALID",
        "CANARY_EXECUTION_FAILED",
        "CANARY_MEDIA_MUST_BE_DISABLED",
        "CANARY_NOT_QUIESCENT",
        "CANARY_WORKER_CONFIGURATION_INVALID",
        "CHAPTER_NOT_AVAILABLE",
        "CONCURRENCY_BUDGET_EXCEEDED",
        "DURABLE_RUN_INVALID",
        "DURABLE_TURN_INVALID",
        "GENERATION_BATCH_INVALID",
        "GENERATION_DRAIN_TIMEOUT",
        "GENERATION_FAILURE_BUDGET_EXCEEDED",
        "HTTP_5XX",
        "HTTP_ERROR",
        "HTTP_STATUS_UNEXPECTED",
        "HTTP_UNREACHABLE",
        "INTERNAL_TOKEN_REQUIRED",
        "LIVE_PROVIDER_OPT_IN_REQUIRED",
        "MESSAGE_RESPONSE_INVALID",
        "OPERATIONS_SNAPSHOT_INVALID",
        "PROVIDER_BUDGET_INVALID",
        "PROVIDER_CALL_BUDGET_EXCEEDED",
        "PROVIDER_CALL_COUNT_INVALID",
        "PROVIDER_RETRIES_MUST_BE_DISABLED",
        "REQUEST_BUDGET_EXCEEDED",
        "RESPONSE_JSON_INVALID",
        "RESPONSE_SHAPE_INVALID",
        "RESPONSE_TOO_LARGE",
        "SAFETY_OUTCOME_INVALID",
        "SESSION_RESPONSE_INVALID",
        "SSE_INVALID",
        "SSE_LINE_TOO_LARGE",
        "SSE_TERMINAL_EVENT_MISSING",
        "STOPPED_AFTER_FAILURE",
        "TERMINAL_GENERATION_FAILED",
        "WALL_TIME_BUDGET_EXCEEDED",
    }
)


@dataclass(frozen=True, slots=True)
class _ChildProcessResult:
    returncode: int
    stdout: bytes
    timed_out: bool


def _failure(code: str, *, status: str = "failed") -> str:
    return json.dumps(
        {"schemaVersion": "rqc-canary-result-v1", "status": status, "errorCode": code},
        separators=(",", ":"),
    )


def _child_command() -> tuple[str, str]:
    return sys.executable, str(Path(__file__).resolve())


def _supervise_child(
    *,
    command: tuple[str, ...],
    request: str,
    environ: Mapping[str, str],
    timeout_seconds: float,
    terminate_grace_seconds: float,
) -> _ChildProcessResult:
    deadline = time.monotonic() + timeout_seconds
    child_environ = dict(environ)
    child_environ[_CHILD_MARKER] = "1"
    process = subprocess.Popen(  # noqa: S603 - fixed interpreter/script, no shell
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_environ,
        start_new_session=True,
    )
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, timeout_seconds)
        stdout, _ = process.communicate(
            input=request.encode("utf-8"),
            timeout=remaining,
        )
    except subprocess.TimeoutExpired:
        try:
            process.terminate()
        except ProcessLookupError:
            pass
        try:
            process.communicate(timeout=terminate_grace_seconds)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            process.communicate()
        return _ChildProcessResult(
            returncode=process.returncode,
            stdout=b"",
            timed_out=True,
        )
    return _ChildProcessResult(
        returncode=process.returncode,
        stdout=stdout[: _MAX_CHILD_OUTPUT_BYTES + 1],
        timed_out=False,
    )


def _bounded_number(
    value: object,
    *,
    minimum: float,
    maximum: float,
    integer: bool = False,
) -> bool:
    if integer:
        return type(value) is int and minimum <= value <= maximum
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and minimum <= value <= maximum
    )


def _validated_child_output(result: _ChildProcessResult) -> tuple[str, int] | None:
    if result.timed_out or len(result.stdout) > _MAX_CHILD_OUTPUT_BYTES:
        return None
    try:
        payload = json.loads(result.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("schemaVersion") != "rqc-canary-result-v1":
        return None
    if payload.get("status") == "failed":
        if (
            result.returncode != EXIT_FAILED
            or set(payload) != {"schemaVersion", "status", "errorCode"}
            or not isinstance(payload.get("errorCode"), str)
            or payload.get("errorCode") not in _ALLOWED_CHILD_ERROR_CODES
        ):
            return None
        return json.dumps(payload, separators=(",", ":")), EXIT_FAILED
    expected = {
        "schemaVersion",
        "status",
        "mode",
        "runs",
        "turns",
        "acceptedMessages",
        "outputReady",
        "requests",
        "providerCalls",
        "maxConcurrency",
        "elapsedSeconds",
        "generationDrainSeconds",
        "assessmentDrainSeconds",
    }
    if (
        result.returncode != 0
        or set(payload) != expected
        or payload.get("status") != "passed"
        or payload.get("mode") != "provider"
        or not all(
            _bounded_number(payload.get(name), minimum=1, maximum=1, integer=True)
            for name in ("runs", "turns", "acceptedMessages", "outputReady")
        )
        or not _bounded_number(payload.get("requests"), minimum=1, maximum=32, integer=True)
        or not _bounded_number(payload.get("providerCalls"), minimum=2, maximum=4, integer=True)
        or not _bounded_number(payload.get("maxConcurrency"), minimum=1, maximum=1, integer=True)
        or not all(
            _bounded_number(payload.get(name), minimum=0, maximum=HARD_WALL_SECONDS)
            for name in (
                "elapsedSeconds",
                "generationDrainSeconds",
                "assessmentDrainSeconds",
            )
        )
    ):
        return None
    return json.dumps(payload, separators=(",", ":")), 0


def _child_request() -> Mapping[str, Any] | None:
    raw = sys.stdin.read(_MAX_CHILD_REQUEST_CHARS + 1)
    if len(raw) > _MAX_CHILD_REQUEST_CHARS:
        return None
    try:
        request = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if (
        not isinstance(request, dict)
        or set(request)
        != {
            "confirmLiveProvider",
            "character",
            "chapter",
            "message",
        }
        or request.get("confirmLiveProvider") is not True
        or not all(
            isinstance(request.get(name), str) and bool(request[name])
            for name in ("character", "chapter", "message")
        )
    ):
        return None
    return request


def _run_child(environ: Mapping[str, str]) -> int:
    request = _child_request()
    if environ.get("RQC_DEPLOY_ENV") != "canary" or request is None:
        print(_failure("LIVE_PROVIDER_OPT_IN_REQUIRED"))
        return EXIT_FAILED
    try:
        result = run_provider_canary(
            base_url=environ.get("RQC_CANARY_BASE_URL", ""),
            internal_token=environ.get("RQC_INTERNAL_AUTH_TOKEN", ""),
            character_uid=UUID(request["character"]),
            chapter_uid=UUID(request["chapter"]),
            message=request["message"],
            environ=environ,
        )
    except CanaryError as exc:
        print(_failure(exc.code))
        return EXIT_FAILED
    except Exception:  # parent discards child stderr and validates this bounded code
        print(_failure("CANARY_EXECUTION_FAILED"))
        return EXIT_FAILED
    print(json.dumps(result.as_dict(), separators=(",", ":")))
    return 0


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
) -> int:
    if environ.get(_CHILD_MARKER) == "1":
        return _run_child(environ)
    parser = argparse.ArgumentParser(description="Run one bounded live-provider canary turn.")
    parser.add_argument(
        "--confirm-live-provider",
        action="store_true",
        help=(
            "confirm a paid provider call and that deployed generation and assessment "
            "workers are scaled to zero"
        ),
    )
    parser.add_argument(
        "--character",
        type=UUID,
        default=UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"),
    )
    parser.add_argument(
        "--chapter",
        type=UUID,
        default=UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166"),
    )
    parser.add_argument("--message", default="여기 자주 와?")
    args = parser.parse_args(argv)
    if environ.get("RQC_DEPLOY_ENV") != "canary" or not args.confirm_live_provider:
        print(_failure("LIVE_PROVIDER_OPT_IN_REQUIRED", status="refused"), file=sys.stderr)
        return EXIT_REFUSED
    request = json.dumps(
        {
            "confirmLiveProvider": True,
            "character": str(args.character),
            "chapter": str(args.chapter),
            "message": args.message,
        },
        separators=(",", ":"),
    )
    try:
        child = _supervise_child(
            command=_child_command(),
            request=request,
            environ=environ,
            timeout_seconds=HARD_WALL_SECONDS,
            terminate_grace_seconds=TERMINATE_GRACE_SECONDS,
        )
    except Exception:  # fail closed without printing child, DB, or credential details
        print(_failure("CANARY_EXECUTION_FAILED"), file=sys.stderr)
        return EXIT_FAILED
    if child.timed_out:
        print(_failure("WALL_TIME_BUDGET_EXCEEDED"), file=sys.stderr)
        return EXIT_FAILED
    validated = _validated_child_output(child)
    if validated is None:
        print(_failure("CANARY_CHILD_RESULT_INVALID"), file=sys.stderr)
        return EXIT_FAILED
    output, status = validated
    print(output, file=sys.stdout if status == 0 else sys.stderr)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
