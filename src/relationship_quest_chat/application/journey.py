from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.application.errors import (
    BadCursor,
    BadRequest,
    ChapterNotAvailable,
    PlaythroughNotFound,
    RuntimeUseCaseError,
    SessionCreateFailed,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    CARRYOVER_LINEAGE_OPEN,
    CHAPTER_LOCKED,
    DEFAULT_LOCAL_USER_ID,
    OPEN_STATUSES,
    RunRecord,
    _axes,
    _resolve_meeting_context,
    _session_run_id,
    lineage_chain,
    opening_line_for,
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
        playthrough_id: str | None = None,
        run_id: str | None = None,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        # 이 run의 voice-service 보이스 세트. 매핑(캐릭터→성우)의 정본은 플랫폼
        # api라 여기서는 해석 없이 pin만 한다. None이면 음성 없는 run이다.
        voice_set: str | None = None,
        user_display_name: str | None = None,
        opening_line: str | None = None,
    ) -> dict[str, Any]:
        active = self._handle._repository.find_active_playthrough(
            user_id=user_id, character_uid=character_uid
        )
        selected_release_id = active.content_release_id if active is not None else None
        if playthrough_id is not None:
            if active is None or active.playthrough_id != playthrough_id:
                raise BadRequest("active playthrough not found")
            selected_release_id = active.content_release_id
        if carryover_from_run_id is not None:
            predecessor = self._handle.record(carryover_from_run_id, user_id=user_id)
            if predecessor is None or predecessor.content is None:
                raise BadRequest("carryover run not found")
            if active is None:
                raise BadRequest("active playthrough not found")
            if predecessor.quest_session_id != active.playthrough_id:
                raise BadRequest("carryover run belongs to another playthrough")
            if predecessor.content.ref.release_id != active.content_release_id:
                raise RuntimeUseCaseError(
                    "carryover run content release differs from active playthrough"
                )
        content = self._handle.current_content(
            character_uid,
            chapter_uid,
            release_id=selected_release_id,
        )
        chapter_content = content.chapter
        if (
            self._handle._generated_session_opening_enabled
            and content.generation.prompt_frame.writer.opening_turn_block is None
        ):
            raise SessionCreateFailed("generated opening prompt is unavailable")
        assets = chapter_content.assets
        contract = chapter_content.contract
        initial_state = chapter_content.definition.initial_state
        if carryover_from_run_id is not None:
            # Carryover is owner-scoped too: another user's PASS run is not found
            # (existence hiding), so it cannot be used to open a chapter here.
            quest_session_id, prior_archives = self._resolve_carryover(
                character_uid,
                chapter_uid,
                carryover_from_run_id,
                user_id=user_id,
                content=content,
            )
            if playthrough_id is not None and quest_session_id != playthrough_id:
                raise BadRequest("carryover run belongs to another playthrough")
            creates_playthrough = False
        elif playthrough_id is not None:
            # A retry stays in the canonical playthrough without pretending that the
            # failed run is a successful memory/carryover source. Previous PASS
            # chapters are reconstructed independently below.
            quest_session_id = playthrough_id
            prior_archives = self._passed_predecessor_archives(
                playthrough_id=playthrough_id,
                user_id=user_id,
                content=content,
            )
            creates_playthrough = False
        else:
            # Legacy `POST /v1/runs` callers also join the canonical ACTIVE
            # playthrough. The user-scoped session command is preferred, but leaving
            # this path capable of creating a second ACTIVE lineage would defeat the
            # storage invariant and make card projection ambiguous.
            if active is not None:
                playthrough_id = active.playthrough_id
                quest_session_id = active.playthrough_id
                prior_archives = self._passed_predecessor_archives(
                    playthrough_id=active.playthrough_id,
                    user_id=user_id,
                    content=content,
                )
                creates_playthrough = False
            else:
                # A later chapter cannot begin a fresh journey. Its predecessor PASS
                # must belong to the canonical playthrough it joins.
                if chapter_content.required_predecessors and not self._has_eligible_carryover(
                    character_uid, chapter_uid, user_id=user_id, content=content
                ):
                    raise BadRequest(CHAPTER_LOCKED)
                quest_session_id = f"quest_{uuid.uuid4().hex[:12]}"
                prior_archives = ()
                creates_playthrough = True

        resolved_meeting_context = _resolve_meeting_context(
            chapter_content.definition.chapter_key,
            meeting_context,
            authored_contexts=chapter_content.definition.scene.meeting_contexts,
        )
        if resolved_meeting_context is not None:
            chapter_content.definition.scene.meeting_context_fact(resolved_meeting_context.value)
        pipeline = self._handle.pipeline_for(
            content=content,
            prior_archives=prior_archives,
        )

        run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        # 플랫폼이 단계마다 다른 첫 마디를 정해 보낼 수 있다. 안 주면 예전처럼
        # 챕터 공통 문구다 — 이 서비스는 어느 캐릭터의 몇 단계인지에 따른 연출을
        # 알지 못하므로, 그 판단은 보내는 쪽이 한다.
        opening = (
            None
            if self._handle._generated_session_opening_enabled
            else (opening_line or opening_line_for(chapter_content.definition.chapter_key))
        )
        snapshot = self._handle._runtime.start(
            run_id,
            contract=contract,
            initial_state=initial_state,
            assets=assets,
            opening_dialogue=opening,
        )
        new_run = NewRun(
            run_id=run_id,
            user_id=user_id,
            quest_session_id=quest_session_id,
            # A carryover run joins its predecessor's lineage; a fresh run opens one.
            new_quest_session=creates_playthrough,
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=(
                resolved_meeting_context.value if resolved_meeting_context is not None else None
            ),
            carryover_from_run_id=carryover_from_run_id,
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
            quest_session_id=quest_session_id,
            snapshot=snapshot,
            pipeline=pipeline,
            persona=content.character.persona,
            meeting_context=resolved_meeting_context,
            voice_set=voice_set,
            user_display_name=user_display_name,
            prev_axes=_axes(snapshot.state),
            prior_archives=prior_archives,
            carryover_from_run_id=carryover_from_run_id,
            content=content,
            chapter_content=chapter_content,
            character_display_name=content.character.name,
            character_slug=content.character.character_slug,
            chapter_slug=chapter_content.chapter_slug,
        )
        self._handle._runs[run_id] = rec
        return self._query._dto(rec, character_dialogue=None, route=None, reaction=None)

    def character_journey(
        self,
        character_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        """Return the server-authoritative card state for one user and character.

        PASS is deliberately sticky: once any run for a chapter in the canonical
        playthrough passed, later history cannot downgrade its card. Free-chat access
        is an earned capability derived from any completed playthrough, not a mutable
        boolean copied into another table.
        """

        active = self._handle._repository.find_active_playthrough(
            user_id=user_id, character_uid=character_uid
        )
        completed = self._handle._repository.find_latest_completed_playthrough(
            user_id=user_id, character_uid=character_uid
        )
        selected = active or completed
        release_id = selected.content_release_id if selected is not None else None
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
        runs = (
            self._handle._repository.list_playthrough_runs(
                playthrough_id=selected.playthrough_id, user_id=user_id
            )
            if selected is not None
            else ()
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
                # An open latest run may have received messages after `started_at`.
                # The playthrough clock follows every run write, so use it for that
                # card while historical terminal cards retain their completion time.
                if selected is not None and latest.run_id == selected.latest_run_id:
                    last_activity_at = selected.last_activity_at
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

        if active is not None:
            journey_status = "IN_PROGRESS"
        elif completed is not None:
            journey_status = "COMPLETED"
        else:
            journey_status = "NOT_STARTED"
        return {
            "characterUid": str(detail.character_uid),
            "characterSlug": detail.character_slug,
            "playthroughId": selected.playthrough_id if selected is not None else None,
            "journeyStatus": journey_status,
            "chapters": chapters,
            "capabilities": {
                "freeChat": {
                    "unlocked": completed is not None,
                    "unlockedAt": (
                        completed.completed_at.isoformat()
                        if completed is not None and completed.completed_at is not None
                        else None
                    ),
                }
            },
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
    ) -> dict[str, Any]:
        """Resume the canonical open run, or create exactly one available run.

        The idempotency key is validated at the command boundary. Durable
        idempotency is supplied by the stronger storage invariants: one ACTIVE
        playthrough per user/character and one open run per playthrough. A concurrent
        loser re-reads and returns the winner's transcript.
        """

        if not idempotency_key.strip():
            raise BadRequest("Idempotency-Key must not be empty")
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
        journey = self.character_journey(character_uid, user_id=user_id)
        card = next(
            item
            for item in journey["chapters"]
            if item["chapterUid"] == str(chapter_uid)
        )
        if card["activeRunId"] is not None:
            return self._query.get(card["activeRunId"], user_id=user_id)
        if card["status"] == "LOCKED":
            raise ChapterNotAvailable(CHAPTER_LOCKED)
        if card["status"] == "PASSED":
            raise ChapterNotAvailable("chapter has already been passed")

        playthrough_id = (
            journey["playthroughId"]
            if journey["journeyStatus"] == "IN_PROGRESS"
            else None
        )
        selected_release_id = None
        if playthrough_id is not None:
            active = self._handle._repository.find_active_playthrough(
                user_id=user_id, character_uid=character_uid
            )
            if active is None or active.playthrough_id != playthrough_id:
                raise BadRequest("active playthrough not found")
            selected_release_id = active.content_release_id
        content = self._handle.current_content(
            character_uid,
            chapter_uid,
            release_id=selected_release_id,
        )
        if playthrough_id is not None:
            # A different chapter may own the playthrough's only open slot. It cannot
            # normally be hidden from this journey response, but keep this check
            # defensive against inconsistent historical data.
            open_elsewhere = next(
                (
                    run
                    for run in self._handle._repository.list_playthrough_runs(
                        playthrough_id=playthrough_id, user_id=user_id
                    )
                    if run.snapshot.status in OPEN_STATUSES
                ),
                None,
            )
            if open_elsewhere is not None:
                raise ChapterNotAvailable("another chapter session is already in progress")

        predecessor_id = carryover_from_run_id
        if playthrough_id is not None and predecessor_id is None:
            predecessor_id = self._latest_passed_predecessor_id(
                playthrough_id=playthrough_id,
                user_id=user_id,
                content=content,
            )
        try:
            return self.create(
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                meeting_context=meeting_context,
                carryover_from_run_id=predecessor_id,
                playthrough_id=playthrough_id,
                run_id=requested_run_id,
                user_id=user_id,
                voice_set=voice_set,
                user_display_name=user_display_name,
                opening_line=opening_line,
            )
        except (OpenRunExists, ChapterRepositoryError, ValueError) as exc:
            # Only turn a storage race into success when the exact requested chapter
            # now has an open run. All genuine validation errors retain their meaning.
            refreshed = self.character_journey(character_uid, user_id=user_id)
            refreshed_card = next(
                item
                for item in refreshed["chapters"]
                if item["chapterUid"] == str(chapter_uid)
            )
            if refreshed_card["activeRunId"] is not None:
                return self._query.get(refreshed_card["activeRunId"], user_id=user_id)
            if isinstance(exc, ChapterRepositoryError) and not isinstance(exc, OpenRunExists):
                raise SessionCreateFailed(str(exc)) from exc
            raise

    def _passed_predecessor_archives(
        self,
        *,
        playthrough_id: str,
        user_id: str,
        content: RunContentBundle,
    ) -> tuple[ChapterDialogueArchive, ...]:
        runs = self._handle._repository.list_playthrough_runs(
            playthrough_id=playthrough_id, user_id=user_id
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
                playthrough_id,
                chapter_uid=selected.chapter_uid,
            )
            if archive is None:
                raise SessionCreateFailed("PASS run could not be archived")
            archives.append(archive)
        return tuple(archives)

    def _latest_passed_predecessor_id(
        self,
        *,
        playthrough_id: str,
        user_id: str,
        content: RunContentBundle,
    ) -> str | None:
        predecessors = content.chapter.required_predecessors
        if not predecessors:
            return None
        runs = self._handle._repository.list_playthrough_runs(
            playthrough_id=playthrough_id, user_id=user_id
        )
        required = predecessors[-1]
        return next(
            (
                run.run_id
                for run in reversed(runs)
                if run.chapter_uid == required
                and run.snapshot.settlement is not None
                and run.snapshot.settlement.outcome is ChapterOutcome.PASS
            ),
            None,
        )

    def _resolve_carryover(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        content: RunContentBundle | None = None,
    ) -> tuple[str, tuple[ChapterDialogueArchive, ...]]:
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
        return rec.quest_session_id, chain

    def _has_eligible_carryover(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str,
        content: RunContentBundle,
    ) -> bool:
        """Whether this owner could attach a legal predecessor chain to `chapter_uid`.

        Same eligibility as `carryover_options`'s `options` list — a later chapter
        is unlocked iff at least one of the owner's runs would be accepted as
        carryover. Occupied lineages do not count (an in-progress child already
        holds that chain).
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
        """Whether this run's quest session already holds an ACTIVE/RESOLVING run.

        Scoped to the run's own owner, which is the whole population that can share a
        quest session — `quest_sessions` is keyed by (user, character)."""

        return any(
            run.quest_session_id == rec.quest_session_id and run.snapshot.status in OPEN_STATUSES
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
        active = self._handle._repository.find_active_playthrough(
            user_id=user_id, character_uid=character_uid
        )
        content = self._handle.current_content(
            character_uid,
            chapter_uid,
            release_id=active.content_release_id if active is not None else None,
        )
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
                    "questSessionId": rec.quest_session_id,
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

    def playthrough_history(
        self,
        *,
        user_id: str,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Return an owner-scoped, stable keyset page of gameplay lineages."""

        if not 1 <= limit <= 100:
            raise BadCursor("limit must be between 1 and 100")
        before = _decode_playthrough_cursor(cursor) if cursor else None
        rows = self._handle._repository.list_playthroughs(
            user_id=user_id,
            limit=limit + 1,
            before=before,
        )
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cursor = None
        if has_more and page:
            tail = page[-1]
            next_cursor = _encode_playthrough_cursor(
                tail.last_activity_at,
                tail.playthrough_id,
            )
        return {
            "items": [
                {
                    "playthroughId": row.playthrough_id,
                    "characterUid": str(row.character_uid),
                    "contentReleaseId": row.content_release_id,
                    "status": row.status,
                    "createdAt": row.created_at.isoformat(),
                    "lastActivityAt": row.last_activity_at.isoformat(),
                    "runCount": row.run_count,
                    "latestRunId": row.latest_run_id,
                    "latestChapterUid": (
                        str(row.latest_chapter_uid)
                        if row.latest_chapter_uid is not None
                        else None
                    ),
                }
                for row in page
            ],
            "nextCursor": next_cursor,
        }

    def playthrough_runs(
        self,
        playthrough_id: str,
        *,
        user_id: str,
    ) -> dict[str, Any]:
        """Return a lineage transcript index after enforcing ownership in storage."""

        try:
            runs = self._handle._repository.list_playthrough_runs(
                playthrough_id=playthrough_id,
                user_id=user_id,
            )
        except UnknownRun as exc:
            raise PlaythroughNotFound(playthrough_id) from exc
        return {
            "playthroughId": playthrough_id,
            "runs": [
                {
                    "runId": run.run_id,
                    "chapterUid": str(run.chapter_uid),
                    "status": run.snapshot.status.value,
                    "turnCount": len(run.snapshot.dialogue_turns),
                    "carryoverFromRunId": run.carryover_from_run_id,
                }
                for run in runs
            ],
        }


def _encode_playthrough_cursor(last_activity_at: datetime, playthrough_id: str) -> str:
    payload = json.dumps(
        [last_activity_at.isoformat(), playthrough_id],
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_playthrough_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        value = json.loads(base64.urlsafe_b64decode(padded).decode())
        timestamp = datetime.fromisoformat(value[0])
        playthrough_id = value[1]
        if timestamp.tzinfo is None or not isinstance(playthrough_id, str) or not playthrough_id:
            raise BadCursor
        return timestamp, playthrough_id
    except (binascii.Error, IndexError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise BadCursor("invalid playthrough cursor") from error
