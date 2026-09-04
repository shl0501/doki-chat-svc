"""api-svc (platform api) outbound client for the terminal-delivery outbox."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import API_SVC_APPLY_TERMINAL
from relationship_quest_chat.domain.turn_output import TerminalDeliveryJob
from relationship_quest_chat.ports.terminal_delivery_repository import TerminalDeliveryOutcome


class ApiSvcHttpError(RuntimeError):
    """api-svc did not accept the terminal event."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.retryable = retryable


class HttpTerminalDeliveryClient:
    """POST one terminal generation event to the platform api's internal endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        internal_token: str | None = None,
        timeout_seconds: float = 10.0,
        opener=urlopen,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._timeout_seconds = timeout_seconds
        self._opener = opener

    def deliver(self, job: TerminalDeliveryJob) -> TerminalDeliveryOutcome:
        payload_bytes = json.dumps(
            terminal_delivery_body(job),
            ensure_ascii=False,
        ).encode()
        request = Request(
            f"{self._base_url}{API_SVC_APPLY_TERMINAL.path}",
            data=payload_bytes,
            method=API_SVC_APPLY_TERMINAL.method,
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        if self._internal_token:
            request.add_header("X-RQC-Internal-Token", self._internal_token)
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                try:
                    payload = json.loads(response.read())
                except (json.JSONDecodeError, TypeError, UnicodeDecodeError) as exc:
                    raise ApiSvcHttpError(
                        "invalid terminal delivery response",
                        status_code=_response_status(response),
                        code="CONTRACT_VIOLATION",
                        retryable=False,
                    ) from exc
                outcome = payload.get("outcome") if isinstance(payload, dict) else None
                if outcome in {"new", "replay"}:
                    return TerminalDeliveryOutcome.APPLIED
                if outcome == "obsolete":
                    return TerminalDeliveryOutcome.OBSOLETE
                raise ApiSvcHttpError(
                    "unknown terminal delivery outcome",
                    status_code=_response_status(response),
                    code="CONTRACT_VIOLATION",
                    retryable=False,
                )
        except HTTPError as exc:
            try:
                error_code = _http_error_code(exc)
            except TimeoutError as body_error:
                raise ApiSvcHttpError(
                    "api-svc conflict response timed out",
                    status_code=exc.code,
                    code="TIMEOUT",
                    retryable=True,
                ) from body_error
            except URLError as body_error:
                raise ApiSvcHttpError(
                    "api-svc conflict response is unreachable",
                    status_code=exc.code,
                    code=(
                        "TIMEOUT"
                        if isinstance(body_error.reason, TimeoutError)
                        else "NETWORK_ERROR"
                    ),
                    retryable=True,
                ) from body_error
            except OSError as body_error:
                raise ApiSvcHttpError(
                    "api-svc conflict response is unreachable",
                    status_code=exc.code,
                    code="NETWORK_ERROR",
                    retryable=True,
                ) from body_error
            raise ApiSvcHttpError(
                f"api-svc terminal apply failed with HTTP {exc.code}",
                status_code=exc.code,
                code=error_code,
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except URLError as exc:
            raise ApiSvcHttpError(
                "api-svc is unreachable",
                code=("TIMEOUT" if isinstance(exc.reason, TimeoutError) else "NETWORK_ERROR"),
                retryable=True,
            ) from exc
        except TimeoutError as exc:
            raise ApiSvcHttpError(
                "api-svc timed out", code="TIMEOUT", retryable=True
            ) from exc


def terminal_delivery_body(job: TerminalDeliveryJob) -> dict[str, object]:
    return {
        "userId": job.user_id,
        "clientMessageId": job.client_message_id,
        "generationJobId": job.job_id,
        "runId": job.run_id,
        "turnNo": job.turn_no,
        "generationAttempt": job.generation_attempt,
        "executionMode": job.execution_mode.value,
        "eventId": job.event_id,
        "eventType": job.event_type,
        "occurredAt": _normalize_datetime(job.created_at).isoformat(),
        "data": dict(job.payload),
    }


def _normalize_datetime(value: datetime | float | None) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, tz=UTC)
    return datetime.now(UTC)


def _response_status(response: object) -> int:
    status = getattr(response, "status", None)
    return status if isinstance(status, int) else 200


def _http_error_code(error: HTTPError) -> str:
    if error.code in {401, 403}:
        return "AUTHENTICATION_ERROR"
    if error.code == 404:
        return "UNKNOWN_TURN"
    if error.code == 409:
        try:
            payload = json.loads(error.read())
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            return "CONTRACT_VIOLATION"
        detail = payload.get("detail") if isinstance(payload, dict) else None
        code = detail.get("code") if isinstance(detail, dict) else None
        return code if isinstance(code, str) and code else "CONTRACT_VIOLATION"
    if error.code in {400, 422}:
        return "CONTRACT_VIOLATION"
    if error.code == 429:
        return "RATE_LIMITED"
    if error.code >= 500:
        return "UPSTREAM_ERROR"
    return "HTTP_ERROR"


__all__ = [
    "ApiSvcHttpError",
    "HttpTerminalDeliveryClient",
    "TerminalDeliveryOutcome",
    "terminal_delivery_body",
]
