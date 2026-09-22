"""Reply suggestions do not mutate conversation, assessment, or turn admission."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass

from relationship_quest_chat.application.reply_suggestion_execution import (
    ReplySuggestionExecution,
    SuggestionCapacityExceeded,
)
from relationship_quest_chat.application.safety import DEFAULT_SAFETY_POLICY, SafetyAction
from relationship_quest_chat.domain.reply_suggestions import (
    InvalidReplySuggestions,
    validate_based_on_turn_no,
    validate_reply_texts,
)
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.reply_suggestion_repository import (
    PreparedReplySuggestion,
    ReplySuggestionClaim,
    ReplySuggestionRecord,
    ReplySuggestionRepository,
    ReplySuggestionSource,
    ReplySuggestionStale,
    reply_suggestion_response_digest,
)

_LOG = logging.getLogger(__name__)
_PUBLIC_FAILURES = frozenset(
    {"TIMEOUT", "INVALID_OUTPUT", "PROVIDER_UNAVAILABLE", "CONTEXT_TOO_LARGE", "EXECUTION_LOST"}
)


class ReplySuggestionNotReady(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ReplySuggestionResponse:
    run_id: str
    based_on_turn_no: int
    status: str
    suggestion_set_id: str | None = None
    suggestions: tuple = ()
    reason_code: str | None = None
    retry_after_ms: int | None = None

    def to_wire(self):
        return {
            "runId": self.run_id,
            "basedOnTurnNo": self.based_on_turn_no,
            "status": self.status,
            "suggestionSetId": self.suggestion_set_id,
            "suggestions": [{"id": item.id, "text": item.text} for item in self.suggestions],
            "reasonCode": self.reason_code,
            "retryAfterMs": self.retry_after_ms,
        }


class ReplySuggestionService:
    def __init__(
        self,
        repository: ReplySuggestionRepository,
        calls,
        *,
        prepare: Callable[[ReplySuggestionSource, int], PreparedReplySuggestion],
        enabled: bool | Callable[[], bool] = False,
        execution=None,
        safety=DEFAULT_SAFETY_POLICY,
        provider_timeout: float = 2.5,
    ):
        self._repository = repository
        self._calls = calls
        self._prepare = prepare
        self._enabled = enabled
        self._execution = execution or ReplySuggestionExecution()
        self._safety = safety
        self._provider_timeout = provider_timeout

    def enabled(self):
        return self._enabled() if callable(self._enabled) else self._enabled

    async def _context(self, args):
        validate_based_on_turn_no(args["based_on_turn_no"])
        return await self._calls.run(self._repository.context, **args)

    def _view(self, context, record=None):
        kwargs = dict(run_id=context.run_id, based_on_turn_no=context.based_on_turn_no)
        if not self.enabled() or not context.supported:
            return ReplySuggestionResponse(**kwargs, status="disabled")
        if (
            context.admission_closed
            or context.status.value != "ACTIVE"
            or context.based_on_turn_no < context.current_turn_no
            or context.generation_pending
        ):
            return ReplySuggestionResponse(**kwargs, status="stale")
        if context.based_on_turn_no > context.current_turn_no or context.response_digest is None:
            raise ReplySuggestionNotReady("basis response is not committed")
        if record is None:
            return ReplySuggestionResponse(**kwargs, status="not_requested")
        state = record.status.value.lower()
        return ReplySuggestionResponse(
            **kwargs,
            status=state,
            suggestion_set_id=record.set_id,
            suggestions=record.items if state == "ready" else (),
            reason_code=record.failure_code if record.failure_code in _PUBLIC_FAILURES else None,
            retry_after_ms=250 if state == "generating" else None,
        )

    async def get(self, *, run_id: str, user_id: str, based_on_turn_no: int):
        args = dict(run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no)
        context = await self._context(args)
        initial = self._view(context)
        if initial.status != "not_requested":
            return initial
        record = await self._calls.run(self._repository.read, **args)
        return self._view(context, record)

    async def request(self, *, run_id: str, user_id: str, based_on_turn_no: int):
        args = dict(run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no)
        result = await self.get(**args)
        if result.status not in {"not_requested", "generating"} and not (
            result.status == "unavailable" and result.reason_code == "EXECUTION_LOST"
        ):
            return result
        task = None
        if result.status != "generating":
            task = self._execution.start((run_id, based_on_turn_no), lambda: self.generate(**args))
            if task is None:
                raise SuggestionCapacityExceeded("suggestion execution capacity exceeded")
        if task is not None:
            finished = await self._execution.observe(task)
            result = await self.get(**args)
            if result.status == "not_requested" and not finished:
                return ReplySuggestionResponse(
                    run_id, based_on_turn_no, "generating", retry_after_ms=250
                )
            return result

        # Cross-replica owner: bound observation without spawning another provider.
        async def poll():
            while True:
                await asyncio.sleep(0.1)
                current = await self.get(**args)
                if current.status != "generating":
                    return current

        observer = asyncio.create_task(poll())
        try:
            if await self._execution.observe(observer):
                return observer.result()
            return await self.get(**args)
        finally:
            observer.cancel()
            await asyncio.gather(observer, return_exceptions=True)

    def prefetch(self, *, run_id: str, user_id: str, based_on_turn_no: int) -> bool:
        if not self.enabled():
            return False
        args = dict(run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no)
        return (
            self._execution.start((run_id, based_on_turn_no), lambda: self.generate(**args))
            is not None
        )

    def prefetch_for_run(self, run_id: str, based_on_turn_no: int) -> bool:
        if not self.enabled():
            return False

        async def work():
            owner = await self._calls.run(self._repository.owner_id, run_id=run_id)
            await self.generate(run_id=run_id, user_id=owner, based_on_turn_no=based_on_turn_no)

        return self._execution.start((run_id, based_on_turn_no), work) is not None

    async def generate(self, *, run_id: str, user_id: str, based_on_turn_no: int):
        args = dict(run_id=run_id, user_id=user_id, based_on_turn_no=based_on_turn_no)
        claim = None
        started = asyncio.get_running_loop().time()
        try:
            context = await self._context(args)
            if self._view(context).status != "not_requested":
                return
            current = await self._calls.run(self._repository.read, **args)
            if current is not None and not (
                current.status.value == "GENERATING" or current.failure_code == "EXECUTION_LOST"
            ):
                return
            source = await self._calls.run(self._repository.source, **args)
            if reply_suggestion_response_digest(source.character_reply) != context.response_digest:
                return
            prepared = self._prepare(source, based_on_turn_no)
            if (
                prepared.pins.generation_profile_version_id
                != context.content_ref.generation_profile_version_id
            ):
                raise ValueError("suggestion profile differs from run pin")
            request = prepared.request
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "pins": asdict(prepared.pins),
                        "basis": context.response_digest,
                        "messages": [m.as_dict() for m in getattr(request, "messages", ())],
                        "schema": getattr(request, "response_schema", None),
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                ).encode()
            ).hexdigest()
            claimed = await self._calls.run(
                self._repository.claim,
                context=context,
                pins=prepared.pins,
                input_digest=digest,
                lease_seconds=10.0,
            )
            if isinstance(claimed, ReplySuggestionRecord):
                return
            claim = claimed
            if not isinstance(claim, ReplySuggestionClaim):
                raise TypeError("invalid suggestion claim")
            deadline = asyncio.get_running_loop().time() + 3.0
            if prepared.failure_code:
                await self._fail(claim, prepared.failure_code)
                return
            completion = await self._execution.provider(
                (run_id, based_on_turn_no),
                lambda: prepared.client.complete_structured_async(request),
                timeout=min(
                    self._provider_timeout, max(0, deadline - asyncio.get_running_loop().time())
                ),
            )
            texts = validate_reply_texts(completion.payload)
            for text in texts:
                if any(code in text for code in prepared.forbidden_codes) or any(
                    verdict.action is SafetyAction.BLOCK
                    for verdict in (
                        self._safety.evaluate_input(text),
                        self._safety.evaluate_output(text),
                    )
                ):
                    raise InvalidReplySuggestions("candidate rejected by output policy")
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError()
            committed = await self._calls.run(self._repository.finish, claim=claim, replies=texts)
            emit_operational_event(
                _LOG,
                "reply_suggestions.generated" if committed else "reply_suggestions.stale_discarded",
                count=1,
                latencyMs=round((asyncio.get_running_loop().time() - started) * 1000),
            )
        except ReplySuggestionStale:
            emit_operational_event(_LOG, "reply_suggestions.stale_discarded", count=1)
        except (TimeoutError, InvalidReplySuggestions, AuthorClientError) as error:
            code = (
                "TIMEOUT"
                if isinstance(error, TimeoutError)
                else (
                    "INVALID_OUTPUT"
                    if isinstance(error, InvalidReplySuggestions)
                    or getattr(error, "failure_kind", None) == "response_validation"
                    else "PROVIDER_UNAVAILABLE"
                )
            )
            if claim is not None:
                await self._fail(claim, code)
            if isinstance(error, AuthorClientError) and error.failure_kind == "capacity":
                raise SuggestionCapacityExceeded("provider capacity unavailable") from None
        except asyncio.CancelledError:
            if claim is not None:
                await self._fail(claim, "EXECUTION_LOST")
            raise
        except Exception:
            # Only stable categories are logged; provider exceptions can contain input.
            if claim is not None:
                await self._fail(claim, "PROVIDER_UNAVAILABLE")
                return
            else:
                emit_operational_event(
                    _LOG, "reply_suggestions.failed", reasonCode="PREPARATION_FAILED", count=1
                )
            raise

    async def _fail(self, claim, code):
        await self._calls.run(self._repository.fail, claim=claim, failure_code=code)
        emit_operational_event(_LOG, "reply_suggestions.failed", reasonCode=code, count=1)

    async def aclose(self):
        await self._execution.aclose()
