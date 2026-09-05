from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.assessment_input import (
    lineage_archive_of,
    pass_archive_of,
)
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
    _axes,
    _resolve_meeting_context,
    _session_run_id,
    close_without_settlement,
    lineage_chain,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    NewRun,
    OpenRunExists,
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
        # 이 run의 voice-service 보이스 세트. 매핑(캐릭터→성우)의 정본은 플랫폼
        # api라 여기서는 해석 없이 pin만 한다. None이면 음성 없는 run이다.
        voice_set: str | None = None,
        user_display_name: str | None = None,
        # 폐기 예정. 첫 마디의 정본은 챕터 콘텐츠(`chapterDefinition.opening`)로 옮겼고
        # 플랫폼이 보내는 값은 더 이상 읽지 않는다 — 플랫폼이 전송을 끊을 때까지만 받는다.
        opening_line: str | None = None,
        # 통화가 pin하는 배경. 게이트 없는 챕터에서만 받는다.
        background: str | None = None,
    ) -> dict[str, Any]:
        # 게이트 없는 챕터(통화)는 carryover 규칙 자체가 다르므로 기존 본문에 들어가기
        # 전에 갈라진다 — 판별자는 카탈로그의 **부재값**(턴 예산이 없다)이고 `mode`가
        # 아니다.
        if self._is_free_chat(character_uid, chapter_uid):
            return self._create_free_chat(
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                meeting_context=meeting_context,
                carryover_from_run_id=carryover_from_run_id,
                run_id=run_id,
                user_id=user_id,
                voice_set=voice_set,
                user_display_name=user_display_name,
                background=background,
            )
        if background is not None:
            raise BadRequest("background is FREE_CHAT only")
        # 게이트 챕터를 열기 전에 남아 있는 통화를 끊는다. 열린 run 은 사용자×캐릭터당
        # 하나라(migration 0004) 안 끊으면 저장소가 이 요청을 막는다.
        self._hang_up_open_calls(character_uid, user_id=user_id)
        # 릴리스는 조상에서 물려받는다. 예전에는 회차(playthrough)가 pin했지만 게이트
        # 사슬은 조상과 릴리스가 같아야 했으므로 결과가 같다. 조상이 없는 첫 챕터는
        # 현재 head 로 연다.
        selected_release_id: str | None = None
        # 저장될 조상. 호출자가 지정했으면 그것이고, 재시도 갈래에서는 아래에서
        # 이 소유자의 마지막 선행 PASS run 으로 채워진다.
        ancestor_run_id = carryover_from_run_id
        if carryover_from_run_id is not None:
            predecessor = self._handle.record(carryover_from_run_id, user_id=user_id)
            if predecessor is None or predecessor.content is None:
                raise BadRequest("carryover run not found")
            selected_release_id = predecessor.content.ref.release_id
        content = self._handle.current_content(
            character_uid,
            chapter_uid,
            release_id=selected_release_id,
        )
        chapter_content = content.chapter
        _require_opening_source(content)
        assets = chapter_content.assets
        contract = chapter_content.contract
        initial_state = chapter_content.definition.initial_state
        if carryover_from_run_id is not None:
            # Carryover is owner-scoped too: another user's PASS run is not found
            # (existence hiding), so it cannot be used to open a chapter here.
            prior_archives = self._resolve_carryover(
                character_uid,
                chapter_uid,
                carryover_from_run_id,
                user_id=user_id,
                content=content,
            )
        elif chapter_content.required_predecessors:
            # 조상을 지정하지 않은 재시도. 이 소유자의 PASS 전사를 다시 모으고, 그
            # 사슬의 마지막 run 을 조상으로 **저장까지** 한다. 저장하지 않으면 기억이
            # 이 요청 프로세스 안에만 있고, `lineage_archives_for` 로 계보를 다시
            # 걷는 워커·재기동은 빈 튜플을 보게 되어 조용히 기억 없는 프롬프트가 나간다.
            #
            # `BadRequest`(400)를 유지한다. 세션 커맨드에서 카드 상태 거부권을 걷어낸
            # 뒤(ADR-0017) 이 조건이 그 자리를 물려받아 상태 코드가 409에서 400으로
            # 바뀌지만, 그쪽이 더 정확하다 — 엔진은 "자격이 없다"고 말하지 않는다.
            # 이을 전사가 없어 **만들 수 없는 요청**이다.
            if not self._has_eligible_carryover(
                character_uid, chapter_uid, user_id=user_id, content=content
            ):
                raise BadRequest(CHAPTER_LOCKED)
            prior_archives = self._passed_predecessor_archives(
                user_id=user_id,
                character_uid=character_uid,
                content=content,
            )
            # 아카이브는 자기를 만든 run 을 안다 — 자유 통화 경로와 같은 방식이다.
            ancestor_run_id = prior_archives[-1].run_id
        else:
            prior_archives = ()

        resolved_meeting_context = _resolve_meeting_context(
            chapter_content.definition.chapter_key,
            meeting_context,
            authored_contexts=chapter_content.definition.scene.meeting_contexts,
        )
        if resolved_meeting_context is not None:
            chapter_content.definition.scene.meeting_context_fact(resolved_meeting_context.value)
        pipeline = self._handle.pipeline_for(content=content)

        run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        snapshot = self._handle._runtime.start(
            run_id,
            contract=contract,
            initial_state=initial_state,
            assets=assets,
            opening_dialogue=_authored_opening_text(content),
        )
        new_run = NewRun(
            run_id=run_id,
            user_id=user_id,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=(
                resolved_meeting_context.value if resolved_meeting_context is not None else None
            ),
            carryover_from_run_id=ancestor_run_id,
            content=content,
            voice_set=voice_set,
            user_display_name=user_display_name,
        )
        try:
            self._handle._repository.create_run(new_run, initial_snapshot=snapshot)
        except OpenRunExists as exc:
            # Defense in depth for the race between `_resolve_carryover`'s check and
            # this insert: a storage race must read as 400, not SessionCreateFailed.
            raise BadRequest(CARRYOVER_LINEAGE_OPEN) from exc
        rec = RunRecord(
            run_id=run_id,
            user_id=user_id,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            chapter_key=chapter_content.definition.chapter_key,
            snapshot=snapshot,
            pipeline=pipeline,
            persona=content.character.persona,
            meeting_context=resolved_meeting_context,
            voice_set=voice_set,
            user_display_name=user_display_name,
            prev_axes=_axes(snapshot.state),
            prior_archives=prior_archives,
            carryover_from_run_id=ancestor_run_id,
            content=content,
            chapter_content=chapter_content,
            character_display_name=content.character.name,
            character_slug=content.character.character_slug,
            chapter_slug=chapter_content.chapter_slug,
        )
        self._handle._runs[run_id] = rec
        return self._query._dto(rec, character_dialogue=None, route=None, reaction=None)

    def _hang_up_open_calls(self, character_uid: UUID, *, user_id: str) -> None:
        """새 플레이스루를 시작하기 직전에 남아 있는 통화를 끊는다.

        아무도 닫지 않으면 그 통화는 영원히 ACTIVE 로 남아 사용자의 여정에 유령으로 걸린다.
        접속이 늘 새 통화라는 규칙(`_create_free_chat`)과 같은 처방을 여기서도 쓴다.

        범위는 **소유자×캐릭터**다 — 열린 run 이 그 축으로 하나이므로(migration 0004),
        남은 통화를 안 닫으면 다시 시작 자체가 막힌다. 예전에는 완주한 playthrough 안만 봤다.

        게이트가 있는 run 은 건드리지 않는다 — 정산 없이 닫을 수 없기 때문이다. 그런 run 이
        열려 있으면 저장소가 먼저 거절한다.
        """

        for run in self._handle._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        ):
            if run.snapshot.status not in OPEN_STATUSES:
                continue
            if run.snapshot.contract.gate_table is not None:
                continue
            close_without_settlement(self._handle, self._handle.sync(run))

    def _is_free_chat(self, character_uid: UUID, chapter_uid: UUID) -> bool:
        """이 챕터가 게이트 없는 자유 대화인지 — 카탈로그의 턴 예산 부재로 판정한다."""

        try:
            detail = self._handle._content_repository.character_detail(character_uid)
        except (ValueError, LookupError, ContentNotPublished):
            # 알 수 없는 캐릭터·미발행 릴리스는 여기서 판정하지 않는다 — 기존 경로가
            # 자기 에러로 보고하게 두고, 이 함수는 "게이트 없는 챕터인가"만 답한다.
            return False
        item = next(
            (
                chapter
                for chapter in detail.chapters
                if chapter.chapter_uid == chapter_uid
            ),
            None,
        )
        return item is not None and item.turn_limit is None

    def _create_free_chat(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        meeting_context: str | None,
        carryover_from_run_id: str | None,
        run_id: str | None,
        user_id: str,
        voice_set: str | None,
        user_display_name: str | None,
        background: str | None,
    ) -> dict[str, Any]:
        """통화 한 통을 연다 — 이 사람의 사슬에 이어 붙는 새 run 이다.

        재개는 없다(제품 규칙 §2.6): 접속은 늘 새 통화이므로 끊기를 못 받은 ACTIVE
        통화가 남아 있으면 먼저 계보에 넣고 닫는다. 계보는 호출자가 고르지 못한다 —
        선행 챕터의 PASS 전사 뒤에 지난 통화들이 순서대로 붙고, `carryover_from_run_id`
        는 그 사슬의 마지막 run 이다.

        **"완주했는가"는 여기서 묻지 않는다**(api-svc ADR-0017). 완주는 회차 개념이고
        회차는 제품 상태라 api-svc 것이다. 우리가 거절하는 것은 자격이 아니라 조립 불가다 —
        선행 챕터의 전사가 없으면 아래에서 막힌다.
        """

        if carryover_from_run_id is not None:
            raise BadRequest(
                "free chat computes its own lineage; carryoverFromRunId is not accepted"
            )
        if meeting_context is not None:
            raise BadRequest("meetingContext is not accepted for free chat")
        owner_runs = self._handle._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        )
        if not owner_runs:
            # 이 캐릭터로 아무것도 한 적이 없다 — 이을 사슬이 없다.
            raise ChapterNotAvailable(CHAPTER_LOCKED)
        content = self._handle.current_content(character_uid, chapter_uid)
        chapter_content = content.chapter
        _require_opening_source(content)
        try:
            assets = chapter_content.assets_for(background)
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

        # 열린 run 은 **사용자×캐릭터당 하나**다(0004). 재도전 중인 게이트 run 이 있어도
        # 저장소가 막으므로, 여기서 먼저 보고 정확한 이유를 말해야 한다(안 그러면
        # "통화가 이미 열렸다"로 잘못 나간다).
        for run in self._handle._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        ):
            if run.snapshot.status not in OPEN_STATUSES:
                continue
            if run.snapshot.contract.gate_table is not None:
                # 게이트 run 은 정산 없이 닫을 수 없다 — 조용히 접지 않고 거절한다.
                raise ChapterNotAvailable("another chapter session is already in progress")
            close_without_settlement(self._handle, self._handle.sync(run))

        prior: list[ChapterDialogueArchive] = list(
            self._passed_predecessor_archives(
                user_id=user_id, character_uid=character_uid, content=content
            )
        )
        for run in owner_runs:
            if run.chapter_uid != chapter_uid:
                continue
            archive = lineage_archive_of(run.snapshot, chapter_uid=chapter_uid)
            if archive is not None:
                prior.append(archive)
        prior_archives = tuple(prior)
        if not prior_archives:
            # `_passed_predecessor_archives`가 빈 튜플을 돌려줄 수 있는 유일한 경우는
            # 이 챕터에 선행이 하나도 없을 때다. 그러면 이어붙일 계보가 없으니 통화를
            # 열 자격도 없다 — `[-1]`로 IndexError를 내지 않고 잠금으로 답한다.
            raise ChapterNotAvailable(CHAPTER_LOCKED)
        predecessor_run_id = prior_archives[-1].run_id

        pipeline = self._handle.pipeline_for(content=content, background=background)
        run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        snapshot = self._handle._runtime.start(
            run_id,
            contract=chapter_content.contract,
            initial_state=chapter_content.definition.initial_state,
            assets=assets,
            opening_dialogue=_authored_opening_text(content),
        )
        new_run = NewRun(
            run_id=run_id,
            user_id=user_id,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=None,
            carryover_from_run_id=predecessor_run_id,
            content=content,
            voice_set=voice_set,
            user_display_name=user_display_name,
            background=background,
        )
        try:
            self._handle._repository.create_run(new_run, initial_snapshot=snapshot)
        except OpenRunExists as exc:
            # 위에서 열린 통화를 이미 닫았으므로 여기까지 오는 것은 경합뿐이다.
            raise BadRequest(FREE_CHAT_ALREADY_OPEN) from exc
        rec = RunRecord(
            run_id=run_id,
            user_id=user_id,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            chapter_key=chapter_content.definition.chapter_key,
            snapshot=snapshot,
            pipeline=pipeline,
            persona=content.character.persona,
            meeting_context=None,
            voice_set=voice_set,
            user_display_name=user_display_name,
            prev_axes=_axes(snapshot.state),
            prior_archives=prior_archives,
            carryover_from_run_id=predecessor_run_id,
            content=content,
            chapter_content=chapter_content,
            character_display_name=content.character.name,
            character_slug=content.character.character_slug,
            chapter_slug=chapter_content.chapter_slug,
        )
        self._handle._runs[run_id] = rec
        return self._query._dto(rec, character_dialogue=None, route=None, reaction=None)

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
        return {
            "chapterUid": str(item.chapter_uid),
            "chapterSlug": item.chapter_slug,
            "status": "IN_PROGRESS" if open_run is not None else "AVAILABLE",
            "activeRunId": None,
            "latestOutcome": None,
            "lastActivityAt": (
                last_activity_at.isoformat() if last_activity_at is not None else None
            ),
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

        runs = self._handle._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        )
        # 릴리스는 가장 최근 run 이 핀한 것을 따른다 — 진행 중인 사슬이 도중에 다른
        # persona·프로필로 바뀌지 않게 하려는 것이고, 예전에 playthrough 가 하던 일이다.
        release_id = runs[-1].content.ref.release_id if runs else None
        detail = self._handle._content_repository.character_detail(
            character_uid,
            release_id=release_id,
        )
        bundles = tuple(
            self._handle.current_content(
                character_uid,
                item.chapter_uid,
                release_id=release_id,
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
                predecessor in passed
                for predecessor in content.chapter.required_predecessors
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
        voice_set: str | None = None,
        user_display_name: str | None = None,
        opening_line: str | None = None,
        background: str | None = None,
    ) -> dict[str, Any]:
        """Resume the canonical open run, or create exactly one available run.

        The idempotency key is validated at the command boundary. Durable
        idempotency is supplied by the storage invariant: one open run per
        user/character. A concurrent loser re-reads and returns the winner's
        transcript.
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
            if (
                persisted.character_uid != character_uid
                or persisted.chapter_uid != chapter_uid
            ):
                raise BadRequest("Idempotency-Key was used for another chapter session")
            return self._query.get(requested_run_id, user_id=user_id)
        if free_chat:
            # 통화는 카드의 `activeRunId`로 재개하지 않는다 — 접속은 늘 새 run이고,
            # 남아 있던 통화를 닫는 일까지 `_create_free_chat`이 한 곳에서 한다.
            return self.create(
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                meeting_context=meeting_context,
                carryover_from_run_id=carryover_from_run_id,
                run_id=requested_run_id,
                user_id=user_id,
                voice_set=voice_set,
                user_display_name=user_display_name,
                background=background,
            )
        # 열린 run 을 소유자 범위로 찾는다 — 예전에는 journey 카드에서 읽었고 그 범위가
        # playthrough 였다. 회차가 엔진을 떠나면서(api-svc ADR-0017) 남는 축은 소유자다.
        owner_runs = self._handle._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        )
        open_run = next(
            (run for run in reversed(owner_runs) if run.snapshot.status in OPEN_STATUSES),
            None,
        )
        if open_run is not None:
            if open_run.chapter_uid == chapter_uid:
                return self._query.get(open_run.run_id, user_id=user_id)
            # 열린 run 은 사용자×캐릭터당 하나다(migration 0004).
            raise ChapterNotAvailable("another chapter session is already in progress")

        # 진행에 대한 거부권은 엔진에 없다(api-svc ADR-0017). 여는 쪽이 정하고, 우리는
        # 만들 수 없는 것만 거절한다 — 선행 전사가 없으면 `_passed_predecessor_archives`
        # 또는 `_resolve_carryover` 가 아래에서 거절한다.
        #
        # 이을 조상도 여는 쪽이 준다. 릴리스는 그 조상에서 물려받아 사슬이 도중에 다른
        # persona·프로필로 갈리지 않게 한다 — 예전에 playthrough 가 하던 일이다.
        selected_release_id = None
        if carryover_from_run_id is not None:
            ancestor = self._handle.record(carryover_from_run_id, user_id=user_id)
            if ancestor is None or ancestor.content is None:
                raise BadRequest("carryover run not found")
            selected_release_id = ancestor.content.ref.release_id
        content = self._handle.current_content(
            character_uid,
            chapter_uid,
            release_id=selected_release_id,
        )
        del content  # 릴리스 해석이 되는지만 확인한다 — `create` 가 다시 읽는다
        try:
            return self.create(
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                meeting_context=meeting_context,
                carryover_from_run_id=carryover_from_run_id,
                run_id=requested_run_id,
                user_id=user_id,
                voice_set=voice_set,
                user_display_name=user_display_name,
            )
        except (OpenRunExists, ChapterRepositoryError, ValueError) as exc:
            # Only turn a storage race into success when the exact requested chapter
            # now has an open run. All genuine validation errors retain their meaning.
            refreshed = next(
                (
                    run
                    for run in reversed(
                        self._handle._repository.list_runs(
                            user_id=user_id, character_uid=character_uid
                        )
                    )
                    if run.chapter_uid == chapter_uid
                    and run.snapshot.status in OPEN_STATUSES
                ),
                None,
            )
            if refreshed is not None:
                return self._query.get(refreshed.run_id, user_id=user_id)
            if isinstance(exc, ChapterRepositoryError) and not isinstance(exc, OpenRunExists):
                raise SessionCreateFailed(str(exc)) from exc
            raise

    def _passed_predecessor_archives(
        self,
        *,
        user_id: str,
        character_uid: UUID,
        content: RunContentBundle,
    ) -> tuple[ChapterDialogueArchive, ...]:
        """선행 챕터들의 PASS 전사. 범위는 playthrough 가 아니라 소유자×캐릭터다.

        회차가 엔진을 떠나면서(api-svc ADR-0017) 남는 축은 소유자뿐이다. 여기서 나는
        `CHAPTER_LOCKED` 는 자격 판단이 아니라 **조립 불가**다 — 프롬프트에 넣을 전사가 없다.
        """
        runs = self._handle._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        )
        archives: list[ChapterDialogueArchive] = []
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
            archive = pass_archive_of(
                selected.snapshot,
                chapter_uid=selected.chapter_uid,
            )
            if archive is None:
                raise SessionCreateFailed("PASS run could not be archived")
            archives.append(archive)
        return tuple(archives)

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
        selected = content or self._handle.current_content(character_uid, chapter_uid)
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

    def _has_eligible_carryover(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str,
        content: RunContentBundle,
    ) -> bool:
        """Whether this owner could attach a legal predecessor chain to `chapter_uid`.

        조상 하나라도 carryover 로 받아들여지면 이 챕터를 열 수 있다. 이미 자식이
        진행 중인 사슬은 세지 않는다.
        """

        for run_id in self._handle.records_for(character_uid, user_id=user_id):
            try:
                self._resolve_carryover(
                    character_uid,
                    chapter_uid,
                    run_id,
                    user_id=user_id,
                    content=content,
                )
            except ValueError:
                continue
            return True
        return False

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
        content = self._handle.current_content(character_uid, chapter_uid)
        options: list[dict[str, Any]] = []
        ineligible: list[dict[str, Any]] = []
        for run_id, rec in self._handle.records_for(character_uid, user_id=user_id).items():
            if rec.character_uid != character_uid:
                continue
            try:
                self._resolve_carryover(
                    character_uid,
                    chapter_uid,
                    run_id,
                    user_id=user_id,
                    content=content,
                )
            except ValueError as exc:
                ineligible.append({"runId": run_id, "reason": str(exc)})
                continue
            assert rec.pass_archive is not None
            options.append(
                {
                    "runId": run_id,
                    "chapterUid": str(rec.chapter_uid),
                    "chapterSlug": rec.chapter_slug,
                    "resultingStage": rec.pass_archive.resulting_stage.value,
                    # user/character 메시지 쌍의 개수(archive.messages 전체 절반).
                    # 저장된 두 완료 모양을 모두 센다. 레거시 제안 경로로 끝난 run은
                    # 일반 턴 + 종단 proposal/final 쌍이고, 정산 전용 finalize로 끝난
                    # run은 종단 쌍을 쓰지 않으므로 일반 턴만이다. 즉 이 수는 아카이브가
                    # 실제로 담은 대화량이지 챕터 예산 소진 여부가 아니다.
                    "turnCount": len(rec.pass_archive.messages) // 2,
                    "eligible": True,
                }
            )
        return {
            "chapterUid": str(chapter_uid),
            "options": options,
            "ineligible": ineligible,
        }
