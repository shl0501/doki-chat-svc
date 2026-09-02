"""api-svc (platform api) outbound client for the terminal-delivery outbox."""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import API_SVC_APPLY_TERMINAL
from relationship_quest_chat.domain.turn_output import TerminalDeliveryJob


class ApiSvcHttpError(RuntimeError):
    """api-svc did not accept the terminal event."""

    def __init__(
        self, message: str, *, status_code: int | None = None, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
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

    def deliver(self, job: TerminalDeliveryJob) -> None:
        payload = json.dumps(terminal_delivery_body(job), ensure_ascii=False).encode()
        request = Request(
            f"{self._base_url}{API_SVC_APPLY_TERMINAL.path}",
            data=payload,
            method=API_SVC_APPLY_TERMINAL.method,
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        if self._internal_token:
            request.add_header("X-RQC-Internal-Token", self._internal_token)
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                response.read()
        except HTTPError as exc:
            raise ApiSvcHttpError(
                f"api-svc terminal apply failed with HTTP {exc.code}",
                status_code=exc.code,
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except URLError as exc:
            raise ApiSvcHttpError("api-svc is unreachable", retryable=True) from exc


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
        "data": dict(job.payload),
    }


__all__ = ["ApiSvcHttpError", "HttpTerminalDeliveryClient", "terminal_delivery_body"]
