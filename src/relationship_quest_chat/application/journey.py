from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.assessment_input import (
    lineage_archive_of,
    pass_archive_of,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntimeViolation
from relationship_quest_chat.application.errors import (
    BadRequest,
    ChapterNotAvailable,
    ContentNotPublished,
    SessionCreateFailed,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    CARRYOVER_LINEAGE_OPEN,
    CHAPTER_LOCKED,
    DEFAULT_LOCAL_USER_ID,
    FREE_CHAT_ALREADY_OPEN,
    OPEN_STATUSES,
    RunRecord,
    _resolve_meeting_context,
    _session_run_id,
    lineage_chain,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    RunContentBundle,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    IdempotencyKeyReused,
    NewRun,
    OpenRunExists,
    PersistedRun,
    SessionCreationPlan,
    UnknownRun,
)


def _authored_opening_text(content: RunContentBundle) -> str | None:
    """첫 마디의 정본은 챕터 콘텐츠다. 저작된 것이 없으면 turn 0은 생성한다(None)."""

    opening = content.chapter.definition.opening
    return opening.text if opening is not None else None


def _require_opening_source(content: RunContentBundle) -> None:
    """run을 넣기 전에 turn 0을 낼 수 있는지 확인한다.

    저작된 첫 마디가 있으면 그것으로 충분하다. 없으면 생성해야 하는데, 오프닝 블록의
    정본은 두 곳이다 — 챕터 번들이 자기 것을 가지면 그것이 이기고, 없을 때만 공유
    frame이 답한다(`split_writer.opening_turn_block`). 둘 다 없으면 이 챕터는 열 수 없다.
    """

    if content.chapter.definition.opening is not None:
        return
    if (
        content.generation.prompt_frame.writer.opening_turn_block is None
        and content.chapter.prompt_bundle.dialogue.opening_block is None
    ):
        raise SessionCreateFailed("generated opening prompt is unavailable")


class JourneyService:
    def __init__(self, handle: RunHandle, query: RunQuery) -> None:
        self._handle = handle
        self._query = query

    def create(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        run_id: str | None = None,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        # 이 run의 voice-service Voice UUID. 매핑(캐릭터→Voice)의 정본은 플랫폼
        # api라 여기서는 해석 없이 pin만 한다. None이면 음성 없는 run이다.
        voice_id: str | None = None,
        user_display_name: str | None = None,
        # 첫 마디는 인자로 받지 않는다 — 정본은 챕터 콘텐츠(`chapterDefinition.opening`)이고
        # `_authored_opening_text(content)` 가 생성 시점에 pin 한다.
        # 통화가 pin하는 배경. 게이트 없는 챕터에서만 받는다.
        background: str | None = None,
        #: 이 세션이 pin할 콘텐츠 언어. 지원 토큰 검증은 HTTP 어댑터가 한다.
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> dict[str, Any]:
        return self._create_session(
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            run_id=run_id or f"run_{uuid.uuid4().hex[:12]}",
            user_id=user_id,
            voice_id=voice_id,
            user_display_name=user_display_name,
            background=background,
            locale=locale,
            resume=False,
        )

    def _create_session(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        meeting_context: str | None,
        carryover_from_run_id: str | None,
        run_id: str,
        user_id: str,
        voice_id: str | None,
        user_display_name: str | None,
        background: str | None,
        locale: str = DEFAULT_CONTENT_LOCALE,
        resume: bool,
    ) -> dict[str, Any]:
        free_chat = self._is_free_chat(character_uid, chapter_uid)
        if background is not None and not free_chat:
            raise BadRequest("background is FREE_CHAT only")
        if free_chat and carryover_from_run_id is not None:
            raise BadRequest(
                "free chat computes its own lineage; carryoverFromRunId is not accepted"
            )
        if free_chat and meeting_context is not None:
            raise BadRequest("meetingContext is not accepted for free chat")
        # Resolve immutable content before acquiring owner/run locks. No pipeline
        # construction or provider I/O occurs inside the repository transaction.
        release_id = None
        if carryover_from_run_id is not None:
            try:
                if getattr(self._handle._repository, "session_heads_enabled", False):
                    predecessor = self._handle._repository.read_run_control(
                        carryover_from_run_id, user_id
                    )
                    release_id = predecessor.content_ref.release_id
                else:
                    predecessor = self._handle._repository.load_run(
                        carryover_from_run_id, user_id=user_id
                    )
                    release_id = predecessor.content.ref.release_id
            except UnknownRun as exc:
                raise BadRequest("carryover run not found") from exc
        content = self._handle.current_content(
            character_uid,
            chapter_uid,
            release_id=release_id,
            locale=locale,
        )
        chapter = content.chapter
        _require_opening_source(content)
        try:
            assets = chapter.assets_for(background) if free_chat else chapter.assets
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc
        context = (
            _resolve_meeting_context(
                chapter.definition.chapter_key,
                meeting_context,
                authored_contexts=chapter.definition.scene.meeting_contexts,
            )
            if not free_chat
            else None
        )
        if context is not None:
            chapter.definition.scene.meeting_context_fact(context.value)
        snapshot = self._handle._runtime.start(
            run_id,
            contract=chapter.contract,
            initial_state=chapter.definition.initial_state,
            assets=assets,
            opening_dialogue=_authored_opening_text(content),
        )

        def plan(owner_runs: tuple[PersistedRun, ...]) -> SessionCreationPlan | PersistedRun:
            open_run = next(
                (run for run in reversed(owner_runs) if run.snapshot.status in OPEN_STATUSES),
                None,
            )
            if resume and not free_chat and open_run is not None:
                if open_run.chapter_uid == chapter_uid:
                    return open_run
                raise ChapterNotAvailable("another chapter session is already in progress")
            if free_chat and not owner_runs:
                raise ChapterNotAvailable(CHAPTER_LOCKED)
            if free_chat and open_run is not None and open_run.snapshot.contract.gate_table:
                raise ChapterNotAvailable("another chapter session is already in progress")
            # Plan completion without mutating a process cache. The adapter applies
            # these completions only with the successful new run/content insert.
            completions = tuple(
                (run, self._handle._runtime.end_without_settlement(run.snapshot))
                for run in owner_runs
                if run.snapshot.status in OPEN_STATUSES and run.snapshot.contract.gate_table is None
            )
            completed = {run.run_id: after for run, after in completions}
            effective_runs = tuple(
                replace(run, snapshot=completed[run.run_id]) if run.run_id in completed else run
                for run in owner_runs
            )
            ancestor_id = carryover_from_run_id
            if free_chat:
                prior = list(self._predecessor_archives(effective_runs, content))
                for run in effective_runs:
                    if run.chapter_uid == chapter_uid:
                        archive = lineage_archive_of(run.snapshot, chapter_uid=chapter_uid)
                        if archive is not None:
                            prior.append(archive)
                if not prior:
                    raise ChapterNotAvailable(CHAPTER_LOCKED)
                ancestor_id = prior[-1].run_id
            elif carryover_from_run_id is not None:
                if chapter.required_predecessors and predecessor.character_uid != character_uid:
                    raise BadRequest("carryover run belongs to a different characterUid")
                self._carryover_from_runs(effective_runs, carryover_from_run_id, content=content)
            elif chapter.required_predecessors:
                # Keep the existing assembly error and the exact full-chain check.
                eligible = False
                for candidate in effective_runs:
                    try:
                        self._carryover_from_runs(effective_runs, candidate.run_id, content=content)
                    except ValueError:
                        continue
                    eligible = True
                    break
                if not eligible:
                    raise BadRequest(CHAPTER_LOCKED)
                ancestor_id = self._predecessor_archives(effective_runs, content)[-1].run_id
            return SessionCreationPlan(
                new_run=NewRun(
                    run_id=run_id,
                    user_id=user_id,
                    character_uid=character_uid,
                    chapter_uid=chapter_uid,
                    meeting_context=context.value if context else None,
                    carryover_from_run_id=ancestor_id,
                    content=content,
                    voice_id=voice_id,
                    user_display_name=user_display_name,
                    background=background,
                    locale=locale,
                ),
                initial_snapshot=snapshot,
                completions=completions,
            )

        def plan_metadata(selection, active_runs):
            resume_id, ancestor_id = self._metadata_decision(
                selection,
                content=content,
                free_chat=free_chat,
                resume=resume,
                carryover_from_run_id=carryover_from_run_id,
                predecessor_character_uid=(
                    predecessor.character_uid if carryover_from_run_id else None
                ),
            )
            if resume_id is not None:
                return next((run for run in active_runs if run.run_id == resume_id), resume_id)
            completions = tuple(
                (run, self._handle._runtime.end_without_settlement(run.snapshot))
                for run in active_runs
                if run.snapshot.contract.gate_table is None
            )
            return SessionCreationPlan(
                new_run=NewRun(
                    run_id=run_id,
                    user_id=user_id,
                    character_uid=character_uid,
                    chapter_uid=chapter_uid,
                    meeting_context=context.value if context else None,
                    carryover_from_run_id=ancestor_id,
                    content=content,
                    voice_id=voice_id,
                    user_display_name=user_display_name,
                    background=background,
                    locale=locale,
                ),
                initial_snapshot=snapshot,
                completions=completions,
                scalar_free_completions=(
                    tuple(
                        (run.run_id, run.state_version, run.used_turns)
                        for run in selection.runs
                        if run.is_free_chat and run.status == "ACTIVE"
                    )
                    if not active_runs
                    else ()
                ),
            )

        metadata_options = {}
        if hasattr(self._handle._repository, "session_heads_enabled"):
            metadata_options = {
                "metadata_planner": plan_metadata,
                "release_id": content.ref.release_id,
            }

        try:
            persisted = self._handle._repository.create_session(
                user_id=user_id,
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                run_id=run_id,
                planner=plan,
                **metadata_options,
            )
        except IdempotencyKeyReused as exc:
            raise BadRequest(str(exc)) from exc
        except OpenRunExists as exc:
            message = FREE_CHAT_ALREADY_OPEN if free_chat else CARRYOVER_LINEAGE_OPEN
            raise BadRequest(message) from exc
        # Rehydrate only after commit, including lineage and a freshly pinned pipeline.
        return self._query.get(persisted.run_id, user_id=user_id)

    @staticmethod
    def _metadata_decision(
        selection, *, content, free_chat, resume, carryover_from_run_id, predecessor_character_uid
    ):
        """Legacy planning rules over scalar metadata; dialogue is loaded after commit."""
        runs = selection.runs
        chapter = content.chapter
        open_run = next(
            (run for run in reversed(runs) if run.status in ("ACTIVE", "RESOLVING")), None
        )
        if resume and not free_chat and open_run is not None:
            if open_run.chapter_uid == chapter.chapter_uid:
                return open_run.run_id, None
            raise ChapterNotAvailable("another chapter session is already in progress")
        if free_chat and not runs:
            raise ChapterNotAvailable(CHAPTER_LOCKED)
        if free_chat and open_run is not None and not open_run.is_free_chat:
            raise ChapterNotAvailable("another chapter session is already in progress")
        for run in runs:
            if run.is_free_chat and run.status == "RESOLVING":
                raise ChapterRuntimeViolation("cannot end a chapter that is RESOLVING")
        effective = tuple(
            replace(run, status="COMPLETED", has_archive=run.used_turns > 0)
            if run.is_free_chat and run.status in ("ACTIVE", "RESOLVING")
            else run
            for run in runs
        )
        required = chapter.required_predecessors

        def predecessors():
            selected = []
            for chapter_uid in required:
                found = next(
                    (
                        run
                        for run in reversed(effective)
                        if run.chapter_uid == chapter_uid and run.passed
                    ),
                    None,
                )
                if found is None:
                    raise ChapterNotAvailable(CHAPTER_LOCKED)
                if not found.has_archive:
                    raise SessionCreateFailed("PASS run could not be archived")
                selected.append(found.run_id)
            return selected

        def carryover(ancestor_id):
            if not required:
                raise BadRequest("this chapter does not accept carryover")
            by_id = {run.run_id: run for run in effective}
            chain, seen = [], set()
            while ancestor_id is not None:
                ancestor = by_id.get(ancestor_id)
                if ancestor is None:
                    raise BadRequest("carryover run not found")
                if ancestor_id in seen:
                    raise BadRequest("carryover lineage contains a cycle")
                seen.add(ancestor_id)
                if not ancestor.has_archive:
                    raise BadRequest("carryover run has no lineage archive")
                chain.append(ancestor.chapter_uid)
                ancestor_id = ancestor.predecessor_id
            chain.reverse()
            if tuple(chain) != required:
                raise BadRequest(
                    "carryover chain does not satisfy required predecessors: "
                    f"expected={required}, actual={tuple(chain)}"
                )
            if any(run.status in ("ACTIVE", "RESOLVING") for run in effective):
                raise BadRequest(CARRYOVER_LINEAGE_OPEN)

        ancestor_id = carryover_from_run_id
        if free_chat:
            prior = predecessors()
            prior.extend(
                run.run_id
                for run in effective
                if run.chapter_uid == chapter.chapter_uid and run.has_archive
            )
            if not prior:
                raise ChapterNotAvailable(CHAPTER_LOCKED)
            ancestor_id = prior[-1]
        elif carryover_from_run_id is not None:
            if required and predecessor_character_uid != content.character.character_uid:
                raise BadRequest("carryover run belongs to a different characterUid")
            carryover(carryover_from_run_id)
        elif required:
            for candidate in effective:
                try:
                    carryover(candidate.run_id)
                except ValueError:
                    continue
                break
            else:
                raise BadRequest(CHAPTER_LOCKED)
            ancestor_id = predecessors()[-1]
        return None, ancestor_id

    @staticmethod
    def _predecessor_archives(
        runs: tuple[PersistedRun, ...],
        content: RunContentBundle,
    ) -> tuple[ChapterDialogueArchive, ...]:
        archives = []
        for predecessor in content.chapter.required_predecessors:
            selected = next(
                (
                    run
                    for run in reversed(runs)
                    if run.chapter_uid == predecessor
                    and run.snapshot.settlement is not None
                    and run.snapshot.settlement.outcome is ChapterOutcome.PASS
                ),
                None,
            )
            if selected is None:
                raise ChapterNotAvailable(CHAPTER_LOCKED)
            archive = pass_archive_of(selected.snapshot, chapter_uid=selected.chapter_uid)
            if archive is None:
                raise SessionCreateFailed("PASS run could not be archived")
            archives.append(archive)
        return tuple(archives)

    @staticmethod
    def _carryover_from_runs(
        runs: tuple[PersistedRun, ...],
        ancestor_id: str,
        *,
        content: RunContentBundle,
    ) -> tuple[ChapterDialogueArchive, ...]:
        required = content.chapter.required_predecessors
        if not required:
            raise BadRequest("this chapter does not accept carryover")
        by_id = {run.run_id: run for run in runs}
        chain = []
        seen = set()
        while ancestor_id is not None:
            ancestor = by_id.get(ancestor_id)
            if ancestor is None:
                raise BadRequest("carryover run not found")
            if ancestor_id in seen:
                raise BadRequest("carryover lineage contains a cycle")
            seen.add(ancestor_id)
            archive = lineage_archive_of(ancestor.snapshot, chapter_uid=ancestor.chapter_uid)
            if archive is None:
                raise BadRequest("carryover run has no lineage archive")
            chain.append(archive)
            ancestor_id = ancestor.carryover_from_run_id
        chain.reverse()
        if tuple(archive.chapter_uid for archive in chain) != required:
            raise BadRequest(
                "carryover chain does not satisfy required predecessors: "
                f"expected={required}, actual={tuple(a.chapter_uid for a in chain)}"
            )
        if any(run.snapshot.status in OPEN_STATUSES for run in runs):
            raise BadRequest(CARRYOVER_LINEAGE_OPEN)
        return tuple(chain)

    def _is_free_chat(self, character_uid: UUID, chapter_uid: UUID) -> bool:
        """이 챕터가 게이트 없는 자유 대화인지 — 카탈로그의 턴 예산 부재로 판정한다."""

        try:
            detail = self._handle._content_repository.character_detail(character_uid)
        except (ValueError, LookupError, ContentNotPublished):
            # 알 수 없는 캐릭터·미발행 릴리스는 여기서 판정하지 않는다 — 기존 경로가
            # 자기 에러로 보고하게 두고, 이 함수는 "게이트 없는 챕터인가"만 답한다.
            return False
        item = next(
            (chapter for chapter in detail.chapters if chapter.chapter_uid == chapter_uid),
            None,
        )
        return item is not None and item.turn_limit is None

    def _free_chat_card(self, item: Any, *, runs: tuple[Any, ...]) -> dict[str, Any]:
        """통화 카드.

        **해금 여부는 여기서 말하지 않는다**(api-svc ADR-0017). 예전에는 "완주한
        playthrough 가 있는가"로 LOCKED/AVAILABLE 을 갈랐는데, 완주는 회차 개념이고 회차는
        제품 상태라 api-svc 것이다. 이 카드는 이 사슬에 통화 run 이 있었는지만 말한다.

        `activeRunId` 는 항상 None 이다 — 통화는 재개하지 않고 접속은 늘 새 run 이다.
        """

        calls = [run for run in runs if run.chapter_uid == item.chapter_uid]
        latest = calls[-1] if calls else None
        open_run = next(
            (run for run in reversed(calls) if run.snapshot.status in OPEN_STATUSES),
            None,
        )
        last_activity_at = None
        if latest is not None:
            last_activity_at = latest.completed_at or latest.started_at
        # 관계도 표시값 — 이 캐릭터 FREE_CHAT 통화 전체의 누적 턴. 닫힌 통화의
        # 전사와 지금 열려 있는 통화의 커밋 턴을 모두 센다. 빈 통화는 0이고,
        # 어디에도 따로 누적하지 않는다(읽을 때 run 원장에서 다시 센다).
        turn_count = sum(len(run.snapshot.dialogue_turns) for run in calls)
        return {
            "chapterUid": str(item.chapter_uid),
            "chapterSlug": item.chapter_slug,
            "status": "IN_PROGRESS" if open_run is not None else "AVAILABLE",
            "activeRunId": None,
            "latestOutcome": None,
            "lastActivityAt": (
                last_activity_at.isoformat() if last_activity_at is not None else None
            ),
            "turnCount": turn_count,
        }

    def character_journey(
        self,
        character_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        """Return the card state for one user and character.

        **진행의 정본은 여기가 아니다**(api-svc ADR-0017). 이 계산은 엔진이 자기 일에 쓰는
        것이고 — 세션 재개 판단이 `activeRunId` 를 읽는다 — 제품이 보는 진행은 api-svc 가
        소유한다.

        범위가 playthrough 가 아니라 **소유자×캐릭터**다. 회차는 제품 상태라 엔진에 담을 곳이
        없고, 남은 것은 run 과 carryover 사슬뿐이다. PASS 는 여전히 sticky 하다 — 그 캐릭터의
        어느 run 이든 한 번 깼으면 나중 이력이 카드를 내리지 않는다.
        """

        runs = self._handle._repository.list_runs(user_id=user_id, character_uid=character_uid)
        # 릴리스는 가장 최근 run 이 핀한 것을 따른다 — 진행 중인 사슬이 도중에 다른
        # persona·프로필로 바뀌지 않게 하려는 것이고, 예전에 playthrough 가 하던 일이다.
        release_id = runs[-1].content.ref.release_id if runs else None
        detail = self._handle._content_repository.character_detail(
            character_uid,
            release_id=release_id,
        )
        # 여기서 읽는 것은 계약(선행 챕터·게이트)뿐이라 언어 사본끼리 같다(발행 게이트가
        # 구조 불일치를 막는다). 마지막 run 이 pin 한 언어를 따르고, run 이 없으면 기본 언어다.
        locale = DEFAULT_CONTENT_LOCALE
        if runs:
            locale = runs[-1].locale
        bundles = tuple(
            self._handle.current_content(
                character_uid,
                item.chapter_uid,
                release_id=release_id,
                locale=locale,
            )
            for item in detail.chapters
        )

        passed: set[UUID] = {
            run.chapter_uid
            for run in runs
            if run.snapshot.settlement is not None
            and run.snapshot.settlement.outcome is ChapterOutcome.PASS
        }
        chapters: list[dict[str, Any]] = []
        for content in bundles:
            item = next(
                chapter
                for chapter in content.journey_chapters
                if chapter.chapter_uid == content.chapter.chapter_uid
            )
            if content.chapter.contract.gate_table is None:
                chapters.append(self._free_chat_card(item, runs=runs))
                continue
            chapter_runs = [run for run in runs if run.chapter_uid == item.chapter_uid]
            latest = chapter_runs[-1] if chapter_runs else None
            open_run = next(
                (run for run in reversed(chapter_runs) if run.snapshot.status in OPEN_STATUSES),
                None,
            )
            latest_outcome = (
                latest.snapshot.settlement.outcome.value
                if latest is not None and latest.snapshot.settlement is not None
                else None
            )
            if item.chapter_uid in passed:
                status = "PASSED"
            elif open_run is not None:
                status = "IN_PROGRESS"
            elif latest_outcome == ChapterOutcome.FAIL.value:
                status = "FAILED"
            elif all(
                predecessor in passed for predecessor in content.chapter.required_predecessors
            ):
                status = "AVAILABLE"
            else:
                status = "LOCKED"
            last_activity_at = None
            if latest is not None:
                last_activity_at = latest.completed_at or latest.started_at
            chapters.append(
                {
                    "chapterUid": str(item.chapter_uid),
                    "chapterSlug": item.chapter_slug,
                    "status": status,
                    "activeRunId": open_run.run_id if open_run is not None else None,
                    "latestOutcome": latest_outcome,
                    "lastActivityAt": (
                        last_activity_at.isoformat() if last_activity_at is not None else None
                    ),
                }
            )

        # `journeyStatus`·`playthroughId`·`capabilities.freeChat` 는 회차 개념이라 여기서
        # 나가지 않는다(api-svc ADR-0017) — 해금 판정은 api-svc 가 자기 단계로 한다.
        return {
            "characterUid": str(detail.character_uid),
            "characterSlug": detail.character_slug,
            "chapters": chapters,
        }

    def resume_or_create_session(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        idempotency_key: str,
        voice_id: str | None = None,
        user_display_name: str | None = None,
        background: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> dict[str, Any]:
        """Resume the canonical open run, or create exactly one available run.

        The optimistic replay lookup avoids planning work for existing keys.
        The owner transaction repeats that lookup before planning any completion
        or insert, including when both initial lookups saw the key missing.
        """

        if not idempotency_key.strip():
            raise BadRequest("Idempotency-Key must not be empty")
        free_chat = self._is_free_chat(character_uid, chapter_uid)
        if background is not None and not free_chat:
            raise BadRequest("background is FREE_CHAT only")
        requested_run_id = _session_run_id(
            user_id=user_id,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            idempotency_key=idempotency_key.strip(),
        )
        try:
            persisted = self._handle._repository.load_run(requested_run_id, user_id=user_id)
        except UnknownRun:
            pass
        else:
            if persisted.character_uid != character_uid or persisted.chapter_uid != chapter_uid:
                raise BadRequest("Idempotency-Key was used for another chapter session")
            return self._query.get(requested_run_id, user_id=user_id)
        return self._create_session(
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            run_id=requested_run_id,
            user_id=user_id,
            voice_id=voice_id,
            user_display_name=user_display_name,
            background=background,
            locale=locale,
            resume=True,
        )

    def _resolve_carryover(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        content: RunContentBundle | None = None,
    ) -> tuple[ChapterDialogueArchive, ...]:
        # §9.4: 선행 목록의 출처는 이 캐릭터의 quest 배열이다. 글로벌
        # `_REQUIRED_PREDECESSOR_CHAPTER_IDS`는 평가·레거시 호출자 전용으로 남기고
        # 서빙에서는 읽지 않는다 — 캐릭터마다 시퀀스가 달라질 수 있기 때문이다.
        # 선행 챕터 목록은 언어 사본끼리 같다(발행 게이트) — 기본 언어 사본으로 읽는다.
        selected = content or self._handle.current_content(
            character_uid, chapter_uid, locale=DEFAULT_CONTENT_LOCALE
        )
        required = selected.chapter.required_predecessors
        if not required:
            raise BadRequest("this chapter does not accept carryover")
        rec = self._handle.record(from_run_id, user_id=user_id)
        if rec is None:
            raise BadRequest("carryover run not found")
        if rec.character_uid != character_uid:
            raise BadRequest("carryover run belongs to a different characterUid")
        chain = lineage_chain(rec)
        if tuple(a.chapter_uid for a in chain) != required:
            raise BadRequest(
                "carryover chain does not satisfy required predecessors: "
                f"expected={required}, actual={tuple(a.chapter_uid for a in chain)}"
            )
        # Checked last, so a run that fails an earlier rule still reports that rule as
        # its reason. A PASS predecessor whose lineage is already being played (the
        # user re-entered the chapter picker and started the same next chapter twice)
        # is a legitimate 400, not a storage accident — see `CARRYOVER_LINEAGE_OPEN`.
        if self._lineage_has_open_run(rec):
            raise BadRequest(CARRYOVER_LINEAGE_OPEN)
        return chain

    def _lineage_has_open_run(self, rec: RunRecord) -> bool:
        """Whether this owner already holds an ACTIVE/RESOLVING run for the character.

        같은 범위가 저장소의 `uq_chapter_runs_open`(사용자×캐릭터)이다.
        """

        return any(
            run.snapshot.status in OPEN_STATUSES
            for run in self._handle._repository.list_runs(
                user_id=rec.user_id, character_uid=rec.character_uid
            )
        )

    def carryover_options(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        """List which of ``user_id``'s runs' quest sessions could carry over into
        ``chapter_uid``.

        Reuses `_resolve_carryover`'s validation per run rather than duplicating the
        eligibility checks — a run lands in `options` iff that call succeeds. The
        repository returns every status, so which runs are eligible stays this store's
        decision, unchanged. Ownership is applied by `_records_for` (which lists only
        this user's runs) rather than by filtering afterwards: another user's run must
        not surface in `ineligible` either, since that leaks its existence and runId.
        """
        # 자격 판정에 쓰는 선행 목록은 언어 사본끼리 같다(발행 게이트) — 기본 언어 사본으로 읽는다.
        content = self._handle.current_content(
            character_uid, chapter_uid, locale=DEFAULT_CONTENT_LOCALE
        )
        options: list[dict[str, Any]] = []
        ineligible: list[dict[str, Any]] = []
        for run_id, rec in self._handle.records_for(character_uid, user_id=user_id).items():
            if rec.character_uid != character_uid:
                continue
            try:
                chain = self._resolve_carryover(
                    character_uid,
                    chapter_uid,
                    run_id,
                    user_id=user_id,
                    content=content,
                )
            except ValueError as exc:
                ineligible.append({"runId": run_id, "reason": str(exc)})
                continue
            archive = chain[-1]
            options.append(
                {
                    "runId": run_id,
                    "chapterUid": str(rec.chapter_uid),
                    "chapterSlug": rec.chapter_slug,
                    "resultingStage": archive.resulting_stage.value,
                    # user/character 메시지 쌍의 개수(archive.messages 전체 절반).
                    # 저장된 두 완료 모양을 모두 센다. 레거시 제안 경로로 끝난 run은
                    # 일반 턴 + 종단 proposal/final 쌍이고, 정산 전용 finalize로 끝난
                    # run은 종단 쌍을 쓰지 않으므로 일반 턴만이다. 즉 이 수는 아카이브가
                    # 실제로 담은 대화량이지 챕터 예산 소진 여부가 아니다.
                    "turnCount": len(archive.messages) // 2,
                    "eligible": True,
                }
            )
        return {
            "chapterUid": str(chapter_uid),
            "options": options,
            "ineligible": ineligible,
        }
